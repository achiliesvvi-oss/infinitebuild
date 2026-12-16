# Card taps and Bluetooth printers on emulators

Emulators have no contactless (NFC) reader and no Bluetooth printer. InfiniteBuild covers both with
a small hook that you add to your app's **debug build only**. Release builds never include it.

## Contactless card taps

`tap_card` (or the YAML step `tap_card: {outcome: declined, amount: 12.50}`) sends a tap with a
public test card to the app:

| Outcome | Test card |
|---|---|
| `approved` | Visa 4242 4242 4242 4242 |
| `declined` | Visa 4000 0000 0000 0002 |
| `insufficient_funds` | Visa 4000 0000 0000 9995 |
| `expired` | Visa 4000 0000 0000 0069 |
| `pin_required` | Mastercard 5555 5555 5555 4444 |
| `timeout` | Visa 4242 4242 4242 4242 (your app should treat it as no answer) |

Fields sent: `brand`, `pan`, `last4`, `outcome`, `amount_minor` (pence/cents), `currency`, `time`.

If the app then calls a payment provider (Stripe, SumUp, Adyen, Square), use `payment_outcome` too,
so the provider's API answers the same way.

### Android (Kotlin), debug source set

```kotlin
// src/debug/java/.../InfiniteBuildCardReceiver.kt
class InfiniteBuildCardReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val tap = CardTap(
            brand = intent.getStringExtra("brand")!!,
            last4 = intent.getStringExtra("last4")!!,
            outcome = intent.getStringExtra("outcome")!!,
            amountMinor = intent.getStringExtra("amount_minor")!!.toLong(),
        )
        CardReader.simulate(tap)   // hand it to the same code path a real reader uses
    }
}
```
```xml
<!-- src/debug/AndroidManifest.xml -->
<receiver android:name=".InfiniteBuildCardReceiver" android:exported="true">
    <intent-filter><action android:name="com.infinitebuild.NFC_TAP" /></intent-filter>
</receiver>
```

### React Native

Register the receiver above in the debug Android build and emit an event to JS, or on iOS
handle the deep link `<yourscheme>://infinitebuild/nfc?...`:

```js
if (__DEV__) {
  Linking.addEventListener('url', ({url}) => {
    if (url.includes('://infinitebuild/nfc')) cardReader.simulate(Object.fromEntries(new URL(url).searchParams));
  });
}
```

### Web

```js
window.addEventListener('infinitebuild:nfc', e => cardReader.simulate(e.detail));
```

## Bluetooth receipt printers

Two options. Either works with the receipts panel, `receipts` and `assert_receipt`.

**1. Print to the network printer in debug builds (simplest).** Point the printer address at
`10.0.2.2:9100` (Android emulator) or `localhost:9100` (iOS simulator, web) instead of the Bluetooth
printer. Same ESC/POS bytes, no Bluetooth needed.

**2. Log what you would send over Bluetooth.** InfiniteBuild picks the bytes up from the log
(tag `InfiniteBuildPrint`) every few seconds and shows the receipt, marked "(bluetooth)":

```kotlin
// debug build: wrap the bytes your Bluetooth printer code would write
object InfiniteBuildPrint {
    fun log(bytes: ByteArray) {
        val job = System.currentTimeMillis().toString(36)
        val parts = bytes.toList().chunked(3000).map { Base64.encodeToString(it.toByteArray(), Base64.NO_WRAP) }
        parts.forEachIndexed { i, p -> Log.i("InfiniteBuildPrint", "job=$job part=${i + 1}/${parts.size} $p") }
    }
}
```
