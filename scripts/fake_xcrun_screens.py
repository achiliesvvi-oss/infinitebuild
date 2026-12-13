"""Shared fake iOS screens (points) for fake_xcrun.py / fake_idb.py."""
SCREENS = {"springboard": [("Settings", "Button", 40, 700, 80, 80), ("Store", "Button", 160, 700, 80, 80)],
           "app": [("Welcome to Store", "StaticText", 20, 100, 353, 40), ("Order", "Button", 40, 300, 313, 60)],
           "checkout": [("Checkout", "StaticText", 20, 100, 353, 40), ("Pay", "Button", 40, 600, 313, 60)],
           "settings": [("Settings", "StaticText", 20, 100, 353, 40)]}
NAV = {("app", "Order"): "checkout", ("springboard", "Store"): "app", ("springboard", "Settings"): "settings"}
