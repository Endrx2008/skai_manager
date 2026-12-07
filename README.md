# skai_manager: SKAI setup wizard and SKAI Manager

The control centre of **SKAI**, the local AI of [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
the setup wizard that runs at first boot, and SKAI Manager for everything after it.
*Italiano: [README.it.md](README.it.md).*

## In Skorpion OS

Already installed in `~/.launcher/`: nothing to download, and there is no release.

The copy in an ISO is the version that was ready when the ISO was built, so this repository may
already have newer updates: they reach Skorpion OS with its next version.

- **SKAI setup wizard** (`wizard.py`, every edition): runs at first boot. It installs Ollama (official
  `install.sh`, asks for the sudo password), lets Ollama answer the browser and the add-ons
  (`OLLAMA_ORIGINS=*`) and downloads the model chosen from the Qwen 2.5 cards. The last card,
  **Ollama of another PC**, installs nothing and links this computer to another one's Ollama, like
  SKAI Manager's Remote PC. Then it gets the SKAI apps ready: adds the user to the group `skai` (so the
  apps can write SKAI_ Memory, from the next login), installs `skaifox-memory` (the memory host of
  SKAI for Firefox, from the latest skaifox release) when Firefox is there, and writes the model in
  `~/.config/skorpion-suite/settings.json`. After a local install an **Add-ons** page offers an
  embedding model (nothing checked by default; the one for the same kind of PC as the chat model is
  preselected). When the setup is over it deletes itself; until then SKAI Manager does nothing.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, every edition):
  - **Apps**: every Skorpion app that uses SKAI is listed here by itself (see [SKAI_APPS.md](SKAI_APPS.md)).
    Turn SKAI on or off for all apps at once or for one app, and choose the model of each app: the chat
    model and, for the apps that search by meaning (sk_notes), the embedding model or none.
    **Automatic** (the default) is the installed model with the most parameters, as before.
  - **Models**: download a Qwen 2.5 model (3B, 7B, 14B *recommended*, 32B, 72B), an embedding model
    or any model found by name in the Ollama library, and remove models. Each installed model shows
    whether it is a chat or an embedding model and which apps use it.
  - **On / Off**: stops or starts the local `ollama.service`.
  - **Remote PC**: use the Ollama of another computer: `skai_remote.py`, started by the user service
    `skai-remote.service`, listens on `127.0.0.1:11434` and passes every connection to that computer,
    so every app keeps working unchanged. The address is kept in `~/.config/skai/remote.json`.
  - **Setup**: everything the wizard installs can be installed, replaced or removed here, also after
    the wizard deleted itself or when there was no Internet during it: Ollama (install, replace with
    the latest version, uninstall keeping or deleting the models), the embedding model, the SKAI_ Memory
    access (group `skai`) and `skaifox-memory` (from the latest skaifox release, or from a `.deb` file
    without Internet). When Ollama is missing SKAI Manager opens on this tab.
  - It is also in the launcher (and in the Cinnamon menu): `skorpion-skai-manager.desktop`, installed in
    `~/.local/share/applications/`.
  - Light and dark theme shared with the launcher, the guide and sk_notes: switched in one of them,
    it changes at once in every open window (also in the wizard).
  - The choices of the Apps tab go to `~/.config/skorpion-suite/settings.json` (with the Ollama address
    and the Automatic model, local or on the remote PC); the apps read them each time they use SKAI.
    The Firefox extension gets them through `~/.mozilla/managed-storage/skai@skorpion.json`.

The internet is needed to install Ollama and to download models; after that SKAI works offline.

## Files

| File | What it is |
|---|---|
| `wizard.py` | SKAI setup wizard (first boot) |
| `skai_manager.py` | SKAI Manager |
| `skai_remote.py` | the forwarder used by Remote PC |
| `skai_settings.py` | reads the choices of the Apps tab and picks the model; the same file is copied in every Python SKAI app |
| `SKAI_APPS.md` | what an app does to appear in the Apps tab and use the model chosen there |
| `skcommon.py` | themes (one theme for every SKAI app, followed live) and desktop detection, the same file as in [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | the launcher and menu entry of SKAI Manager (goes in `~/.local/share/applications/`) |

## Run by hand

```sh
python3 ~/.launcher/skai_manager.py
```

Needs Python 3, PySide6 and `requests`, all part of Skorpion OS.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), founder and maintainer of Skorpion OS.
