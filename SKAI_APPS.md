# SKAI apps: how an app gets its model from SKAI Manager

SKAI Manager lets the user choose, for every Skorpion app that uses the local AI, whether its
SKAI features are on and which Ollama model it uses. This file says what an app has to do to
take part. A new app follows these rules and appears in SKAI Manager by itself: SKAI Manager
does not need to change.

Python apps copy `skai_settings.py` from this repository as it is: it does everything below.

## 1. Be listed: the descriptor

An app is listed in the APPS tab of SKAI Manager when a descriptor file for it exists:

- `~/.local/share/skorpion-suite/apps.d/<id>.json` (`$XDG_DATA_HOME`), written by the app
  itself when it starts (`skai_settings.register_app(...)`), or
- `/usr/share/skorpion-suite/apps.d/<id>.json` (any `$XDG_DATA_DIRS`), installed by the
  app's package.

The user file wins over a system file with the same id.

```json
{
  "id": "sk_notes",
  "name": "sk_notes",
  "description": "Notes: SKAI chat, summaries, questions about the whole vault",
  "models": ["chat", "embedding"],
  "detect": ["/usr/bin/sk-notes"],
  "managed_storage": {"extension_id": "skai@skorpion", "dirs": ["~/.mozilla/managed-storage"]}
}
```

| Key | Meaning |
|---|---|
| `id` | Unique, lowercase, also the key in the settings file |
| `name`, `description` | Shown in SKAI Manager |
| `models` | `"chat"` (talks with a model), `"embedding"` (turns text into vectors) and/or `"vision"` (looks at pictures, section 5). Missing = `["chat"]` |
| `detect` | Optional. Paths: the app is listed only if at least one exists (`~` allowed) |
| `managed_storage` | Optional, for browser extensions that can't read files: see section 4 |

## 2. Read the choice: the settings file

SKAI Manager writes `~/.config/skorpion-suite/settings.json` (`$XDG_CONFIG_HOME`):

```json
{
  "ollama_host": "http://localhost:11434",
  "ollama_model": "qwen2.5:14b",
  "skai_enabled": true,
  "vision_enabled": true,
  "skai_apps": {
    "sk_notes": {"enabled": true, "chat_model": "", "embed_model": ""},
    "sk_images": {"enabled": true}
  }
}
```

| Key | Meaning |
|---|---|
| `skai_enabled` | Switch of all SKAI features. Missing = on |
| `skai_apps.<id>.enabled` | Switch of this app. Missing = on |
| `skai_apps.<id>.chat_model` | `""` or missing = automatic, else a model name |
| `skai_apps.<id>.embed_model` | `""` or missing = automatic, `"off"` = no embedding model, else a model name |
| `ollama_host` | Where Ollama answers |
| `ollama_model` | Kept for older app versions only: the automatic chat model. New code ignores it |

Read the file each time a SKAI feature starts (it is small), so a change in SKAI Manager counts
at once, without restarting the app.

## 3. Pick the model

The app asks Ollama for its models (`GET /api/tags`) and then:

1. **AI off.** If `skai_enabled` or the app's `enabled` is `false`, the SKAI features do not
   run: show the shared "AI unavailable" message.
2. **Chat model.** The chosen `chat_model` if it is installed (`name` or `name:latest`);
   otherwise (automatic, or the chosen model was removed) the installed chat model with the
   most parameters (`details.parameter_size`; the size on disk breaks ties). This automatic
   choice is what every SKAI app did before SKAI Manager could choose.
3. **Embedding model.** `"off"`: none. The chosen one if installed; otherwise the installed
   embedding model with the most parameters; none if there is no embedding model.

An entry is an embedding model when its name contains `embed`, `minilm`, `bge-`, `mxbai`,
`nomic-embed`, `snowflake-arctic-embed` or `granite-embedding`, or its `details.family` /
`details.families` contains `bert`, `nomic-bert`, `xlm-roberta` or `jina-bert-v2`. Embedding
models are never picked as chat models.

The choice is made only in SKAI Manager: apps have no model selector of their own.

## 4. Browser extensions: managed storage

A Firefox extension can't read files in the home folder. When the descriptor has
`managed_storage`, SKAI Manager also writes, in every listed folder,
`<dir>/<extension_id>.json`:

```json
{
  "name": "skai@skorpion",
  "description": "SKAI settings written by SKAI Manager",
  "type": "storage",
  "data": {"skai_enabled": true, "chat_model": "", "embed_model": "",
           "ollama_host": "http://localhost:11434"}
}
```

`skai_enabled` there is already the result of both switches. The extension reads it with
`browser.storage.managed.get()` (no extra permission besides `storage`) and picks the model
with the rules of section 3. If there is no such file (`get()` fails or returns nothing), it
behaves as automatic with the AI on. Firefox reads the file once, when it starts (tested with
Firefox ESR 140): a change made in SKAI Manager reaches the extension after a browser restart.

A Thunderbird add-on with an experiment API can read `settings.json` directly from the
experiment and does not need managed storage.

## 5. The vision model

The model that looks at pictures (sk_images) is not an Ollama model and works with Ollama off or on another PC. It is
SigLIP 2, which turns pictures and words into numbers that can be compared. Only the setup wizard and SKAI Manager
download and remove it (`skai_vision.py`), with the system packages it runs with (ONNX Runtime and NumPy): **an app
downloads nothing**. It looks for the model and, when it is not there, sends the user to SKAI Manager.

| Where | Meaning |
|---|---|
| `vision_enabled` in the settings file | Switch of the vision model (ON / OFF tab). Missing = on. When it is `false` the app looks at no new pictures. `skai_enabled` and `enabled` count too |
| `~/.local/share/skorpion-suite/vision/siglip2-b32-256/` | The model, or the same folder under `/usr/share/` from a package. It is whole only when it has the file `ready` |

In that folder `visual/` (pictures) and `textual/` (words) have `graph.onnx` and `weights.bin`, for ONNX Runtime;
`words/words.db` has the pieces of words. `sk_images/sight.py` is the example to follow. Another model is another `ID` in
`skai_vision.py`, with its files at a fixed revision, size and SHA-256: the numbers of two models can't be compared, so
the app makes them again.
