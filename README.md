# skai_manager — SKAI setup wizard and SKAI Manager

The control centre of **SKAI**, the local AI of [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
the setup wizard that runs at first boot, and SKAI Manager for everything after it.
*Italiano: [README.it.md](README.it.md).*

## In Skorpion OS

Already installed in `~/.launcher/`: nothing to download, and there is no release.

The copy in an ISO is the version that was ready when the ISO was built, so this repository may
already have newer updates: they reach Skorpion OS with its next version.

- **SKAI setup wizard** (`wizard.py`, every edition) — runs at first boot. It installs Ollama (official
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
  - **Models** — download a Qwen 2.5 model (3B, 7B, 14B *recommended*, 32B, 72B) or any model found by
    name in the Ollama library, and remove models. Every Skorpion app uses the installed model with
    the **most parameters**, so one model at a time is enough: SKAI Manager reminds you before each download.
  - **On / Off** — stops or starts the local `ollama.service`.
  - **Remote PC** — use the Ollama of another computer: `skai_remote.py`, started by the user service
    `skai-remote.service`, listens on `127.0.0.1:11434` and passes every connection to that computer,
    so every app keeps working unchanged. The address is kept in `~/.config/skai/remote.json`.
  - Every time it reads the state it writes the model the apps use (the one with the most parameters,
    local or on the remote PC) and the Ollama address in `~/.config/skorpion-suite/settings.json`.

The internet is needed to install Ollama and to download models; after that SKAI works offline.

## Files

| File | What it is |
|---|---|
| `wizard.py` | SKAI setup wizard (first boot) |
| `skai_manager.py` | SKAI Manager |
| `skai_remote.py` | the forwarder used by Remote PC |
| `skcommon.py` | themes and desktop detection, the same file as in [launcher](https://github.com/Endrx2008/launcher) |

## Run by hand

```sh
python3 ~/.launcher/skai_manager.py
```

Needs Python 3, PySide6 and `requests`, all part of Skorpion OS.

## License

GPL-3.0-or-later, see [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), founder and maintainer of Skorpion OS.
