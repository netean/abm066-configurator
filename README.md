# CIDOO ABM066 Keyboard configurator for Linux
### (may work in other operating systems as well)

Also allows you to update the clock on the led display. It drives me crazy that it can't keep good time and even crazier that the tool to adjust this was Windows only.

![The ABM066 layout in the configurator](screenshots/keyboard.png)


Needs only Python 3 and any browser, including Firefox (Yay, no more "this must be run in a chrome based browser you see elsewhere"!). 
Set the keyboard's switch to the middle (wired) position, plug in USB, then:

    python3 abm066.py

Pick a layer, click a key, click its new function, then **Write to keyboard**.
Changes are stored in the keyboard itself; there is no firmware to flash.
Every write is verified, and the previous keymap is saved in `backups/` first.

| Command | Purpose |
| --- | --- |
| `python3 abm066.py dump my.json` | save the keymap |
| `python3 abm066.py restore my.json` | restore a keymap |
| `python3 abm066.py set-clock` | set the display clock to this computer's time |
| `python3 abm066.py clock` | show the time stored by the last sync (not a live reading) |

If you get a permission error:

    sudo cp 70-abm066.rules /etc/udev/rules.d/ && sudo udevadm control --reload

then replug the keyboard.

Notes

- Keycodes are VIA protocol v9. Codes missing from the palette can be entered in
  the Hex box, but the firmware may ignore ones it does not implement.
- Macros can't be edited here.
- The 2.4G dongle (`320f:5088`) is recognised but untested. Bluetooth won't work for the configurator, but once you've written the keymap to the keyboard you can safely detach the usb cable and use bluetooth as normal.

Tested on Fedora 44 (Actually Nobara 44) with Firefox and a usb cable.

**Key labels** in the top bar switches between US and UK ISO. Match it to your
desktop's keyboard layout. UK ISO relabels the board and adds the UK keys and
symbols (`\ |`, `# ~`, `£`, `€`, `¬` and so on) to the palette. It never changes
the keymap itself. More layouts can be added to `LOCALES` in `index.html`.

Built by Claude Opus 5.6

## Screenshot
![The whole configurator page](screenshots/app.png)


## Credits

- **[ricardobeat/cidoo-abm066-tool](https://github.com/ricardobeat/cidoo-abm066-tool)**
  reverse engineered the ABM066's display protocol, which the clock setting here
  is based on. It also has macOS tools for uploading images to the display.
- He did all the heavy lifting for this so HUGE thanks to him for all his hard work
  
- **[VIA](https://github.com/the-via/app)** is the reference for the keymap
  protocol and the v9 keycodes.

## Licence

Copyright (C) 2026 Iain. Licensed under the [GNU GPL v3](LICENSE) or, at your
option, any later version. It comes with no warranty.
