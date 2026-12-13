"""Restaurant/POS features: virtual receipt printer, multi-device scenarios with hop timing,
rush-hour repeats, barcode scanning, network cuts, payment outcomes. Uses the fake adb.
Run from an empty folder:
  INFINITEBUILD_ADB=/path/to/scripts/fake_adb.py INFINITEBUILD_HOME=$PWD/home python /path/to/scripts/selftest_pos.py"""
import asyncio, json, os, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile as _tf
FAKE_STATE = Path(os.environ.get("FAKE_ADB_STATE") or Path(_tf.gettempdir()) / "fakeadb")
os.environ.setdefault("INFINITEBUILD_PRINTER_PORT", "19300")
os.environ.setdefault("INFINITEBUILD_PRINTER_DEVICE_PORTS", "2")
n = 0
def check(c, m):
    global n
    print(("ok   " if c else "FAIL ") + m)
    if not c: sys.exit(1)
    n += 1
def fake(serial): return json.loads((FAKE_STATE / f"{serial}.json").read_text())

async def send(port, data, delay=0.0):
    await asyncio.sleep(delay)
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(data); await w.drain(); w.close()

async def main():
    from infinitebuild import mcp_server as M, network, printer
    from infinitebuild.printer import PRINTER, sample_receipt_bytes, BASE_PORT
    printer.clear(); network.remove_mock(None)
    ports = await PRINTER.start("127.0.0.1")
    check(ports[0] == BASE_PORT and len(ports) == 3, f"printer listening on {ports}")
    # status query answered like a real printer
    r, w = await asyncio.open_connection("127.0.0.1", BASE_PORT)
    w.write(b"\x10\x04\x01"); await w.drain()
    check((await asyncio.wait_for(r.read(1), 3)) == b"\x16", "answers DLE EOT status (printer online)")
    w.close()
    await send(BASE_PORT + 2, sample_receipt_bytes("2001", "18.50")); await asyncio.sleep(0.5)
    rs = printer.list_receipts()
    check(len(rs) == 1 and "TOTAL" in rs[0]["text"] and "18.50" in rs[0]["text"], "receipt text captured")
    check(rs[0]["device"].startswith("emulator-5556"), f"per-device port tags the device ({rs[0]['device']})")
    check({"drawer", "cut"} <= set(rs[0]["events"]), "cash drawer + cut recorded")
    out = await M.receipts(1)
    check("Order #2001" in out[0] and len(out) == 2, "Claude gets receipt text + image")
    from PIL import Image
    im = Image.open(printer.RECEIPTS / f"{rs[0]['id']}.png")
    check(im.width == 576 + 80 and im.height > 500, f"rendered 80mm receipt {im.size}")

    await M.launch_app("com.platter.demo", "all")
    await M.label_device("emulator-5554", "Customer phone")
    await M.label_device("emulator-5556", "Kitchen display")
    Path("flow.yaml").write_text("""
name: Order reaches the kitchen and prints
app: com.platter.demo
roles: {customer: "Customer phone", kitchen: "Kitchen display"}
steps:
  - on: customer
    tap: Menu
  - mark: order placed
  - on: kitchen
    wait_for: Welcome
  - mark: on kitchen screen
  - on: kitchen
    receipt: {contains: "Order #3001", timeout: 10}
  - mark: receipt printed
  - on: customer
    scan: "5012345678900"
  - on: kitchen
    scan: {code: "TABLE-4", mode: sunmi}
  - on: customer
    offline: 0.3
  - repeat: {times: 3, every: 0.2, steps: [{on: customer, back: null}, {on: customer, tap: Menu}]}
""")
    printer_task = asyncio.create_task(send(BASE_PORT, sample_receipt_bytes("3001"), delay=1.5))
    r = await M.run_test("flow.yaml")
    await printer_task
    check("PASSED" in r, "multi-device scenario passes: " + r.splitlines()[0][:100])
    hops = re.findall(r"⏱ (.+?) → (.+?): ([\d.]+)s", r)
    check([h[1] for h in hops] == ["order placed", "on kitchen screen", "receipt printed"], f"hop timeline {hops}")
    check(float(hops[2][2]) >= 1.0, "receipt hop waited for the print")
    cust, kit = fake("emulator-5554"), fake("emulator-5556")
    check("5012345678900" in cust.get("typed", []), "keyboard-wedge scan typed the code")
    check(any("com.sunmi.scanner.ACTION_DATA_CODE_RECEIVED" in b and "TABLE-4" in b for b in kit.get("broadcasts", [])),
          "Sunmi scanner broadcast sent")
    check(cust.get("airplane", [])[-2:] == ["enable", "disable"], "network cut: offline then back online")
    check(cust["screen"] == "menu", "rush-hour repeat ran (ended on the menu)")
    # failing scenario points at the role + step
    Path("bad.yaml").write_text("""
name: Bad flow
roles: {customer: "Customer phone", kitchen: "Kitchen display"}
steps:
  - on: kitchen
    assert_text: {text: "Nope", timeout: 1}
""")
    r = await M.run_test("bad.yaml")
    check("FAILED" in r and "[kitchen]" in r, "failures name the device role")
    # payments
    network.payment_outcome("stripe", "declined", "emulator-5554")
    m = [x for x in network.list_mocks() if x.get("tag") == "payment"]
    check(len(m) == 1 and m[0]["status"] == 402 and m[0]["body"]["error"]["code"] == "card_declined", "Stripe decline mock")
    check(re.search(m[0]["match"], "https://api.stripe.com/v1/payment_intents/pi_3Q/confirm") is not None,
          "matches Stripe confirm URL")
    check(re.search(m[0]["match"], "https://api.stripe.com/v1/terminal/readers/tmr_1/process_payment_intent") is not None,
          "matches Stripe Terminal reader URL")
    network.payment_outcome("stripe", "timeout", "emulator-5554")
    m = [x for x in network.list_mocks() if x.get("tag") == "payment"]
    check(len(m) == 1 and m[0]["delay_ms"] >= 30000, "timeout replaces the previous outcome")
    network.payment_outcome("stripe", "approved", "emulator-5554")
    check(not [x for x in network.list_mocks() if x.get("tag") == "payment"], "approved clears payment mocks")
    for prov, url in [("sumup", "https://api.sumup.com/v0.1/checkouts/abc"), ("square", "https://connect.squareup.com/v2/payments"),
                      ("adyen", "https://checkout-test.adyen.com/v71/payments")]:
        mm = network.payment_outcome(prov, "declined")[0]
        check(re.search(mm["match"], url) is not None, f"{prov} decline matches {url}")
    network.remove_mock(None)
    await PRINTER.stop()
    print(f"\nALL {n} POS CHECKS PASSED")

asyncio.run(main())
