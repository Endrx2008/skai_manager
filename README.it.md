# skai_manager: procedura guidata di SKAI e SKAI Manager

Il centro di controllo di **SKAI**, l'IA locale di [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
la procedura guidata che parte al primo avvio e SKAI Manager per tutto il resto.
*English: [README.md](README.md).*

## In Skorpion OS

È già installato in `~/.launcher/`: non c'è nulla da scaricare e non esiste una release.

La copia in una ISO è la versione pronta nel momento in cui è stata creata, quindi in questo
repository possono esserci già aggiornamenti più recenti: arrivano in Skorpion OS con la versione
successiva.

- **Procedura guidata di SKAI** (`wizard.py`, tutte le edizioni): parte al primo avvio e installa, la
  prima volta e una scelta per pagina, quello che installa SKAI Manager, con gli stessi passi e gli stessi
  elenchi di modelli di SKAI Manager:
  - **Controllo di Internet**: prima della prima pagina (e di nuovo prima di installare) un ping a
    `1.1.1.1` (Cloudflare; una connessione alla sua porta 443 se il ping è filtrato). Con Internet la
    procedura va avanti come sotto.
  - **Niente Internet**: una pagina per collegarsi a una rete, con il cavo e le reti Wi-Fi (segnale,
    salvata, aperta o protetta, rete nascosta, Wi-Fi spento). Usa NetworkManager (`nmcli`), quindi la
    rete resta salvata nel sistema e si ricollega da sola ai login successivi e dopo un riavvio; chiede
    la password di sudo solo se NetworkManager la vuole. *Refresh* rilegge le reti.
    Se si è collegati a una rete che non arriva a Internet (solo locale, oppure che chiede un login nel
    browser, come negli hotel), la pagina dice di che tipo è e propone *Continue on the local network*
    (l'Ollama di un altro PC sulla stessa rete, poi la configurazione va avanti come al solito);
    l'avviso sparisce con *Refresh* e torna con *Check again*. *Don't install SKAI* rimuove la
    procedura senza installare nulla: se cambi idea, SKAI Manager installa tutto quello che installa la
    procedura. La procedura non resta mai per il login successivo: chiudere la sua finestra (Alt + F4)
    fa la stessa domanda, e durante l'installazione non è possibile.
  - **Prima pagina** (solo con Internet): *Choose and install*; *Use the OS without AI*, che spiega che SKAI Manager (nel launcher, nella guida o
    con Alt + F9) può installare tutto più avanti, poi chiude la procedura (Cancel o Esc tornano indietro).
  - **Modello di testo**: il modello con cui parlano le app. La prima scheda, **Ollama di un altro PC**,
    non installa nulla e collega questo computer all'Ollama di un altro, come PC remoto di SKAI Manager;
    poi le schede Qwen 2.5 (3B, 7B, 14B *consigliato*, 32B), ognuna con l'hardware che serve (quelli più grandi,
    come qwen2.5:72b, per nome). Sotto le schede, sempre in vista, si può scegliere per nome qualsiasi modello
    della libreria di Ollama (vedi *Nomi dei modelli* più sotto).
  - **Modelli secondari**: modelli in più, facoltativi: i modelli di embedding di SKAI Manager
    (ricerca per significato), con preselezionato quello della stessa fascia del modello di testo,
    oppure nessuno; e il modello di visione che descrive le foto per la galleria
    [sk_images](https://github.com/Endrx2008/sk_images): uno della famiglia Qwen 3.5 (2B, 4B, 9B), uno di
    Gemma 4 (E2B, E4B, 12B), il piccolo Mirage, oppure nessuno.
  - **Riepilogo**, con il controllo dello spazio su disco, poi un'unica schermata di installazione con
    una barra di avanzamento per passo: Ollama (lo `install.sh` ufficiale, chiede la password di sudo,
    `OLLAMA_ORIGINS=*` perché browser e componenti aggiuntivi lo raggiungano), i modelli e le app SKAI:
    l'utente entra nel gruppo `skai` (le app possono scrivere in SKAI_ Memory dal login successivo),
    `skaifox-memory` (l'host della memoria di SKAI per Firefox, dall'ultima release di skaifox) se c'è
    Firefox, e il modello in `~/.config/skorpion-suite/settings.json`.
  - **Log**: l'ingranaggio in alto (o Ctrl + L) apre un pannello con il log in tempo reale di tutto
    quello che fa la procedura: pagine e scelte, ogni comando con il suo output, le richieste web, ogni
    passo dell'installazione. È salvato anche in `~/.local/state/skai/wizard.log`, che resta dopo che la
    procedura si è cancellata. Le password (sudo e Wi-Fi) non vengono mai scritte: né nel pannello né
    nel file.

  Finita la configurazione si cancella da sola; fino ad allora SKAI Manager non fa nulla.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, tutte le edizioni):
  - **App**: ogni app Skorpion che usa SKAI compare qui da sola (vedi [SKAI_APPS.md](SKAI_APPS.md), in
    inglese). Accendi o spegni SKAI per tutte le app insieme o per una sola, e scegli il modello di ogni
    app: il modello di chat e, per le app che cercano per significato (sk_notes), il modello di embedding
    oppure nessuno. **Automatico** (il valore iniziale) è il modello installato con più parametri, come prima.
  - **Modelli**: scarica uno dei *modelli predefiniti di SKAI* (Qwen 2.5 3B, 7B, 14B *consigliato*, 32B), un modello di
    embedding o qualsiasi modello della libreria di Ollama per nome (vedi *Nomi dei modelli* più sotto),
    e rimuove i modelli. Per ogni
    modello installato dice se è di chat o di embedding e quali app lo usano.
    Ci sono anche i modelli di visione, per famiglia (Qwen 3.5, Gemma 4, Mirage); in **App** scegli quale usa un'app.
  - **Acceso / Spento**: ferma o avvia il servizio locale `ollama.service` e, separatamente, il **motore di
    visione**: un motore solo (llama.cpp) per tutti i modelli di visione Qwen e Gemma, scaricato con il primo.
    Non dipende da Ollama, non apre porte di rete e gira solo mentre un'app ha foto da descrivere.
  - **PC remoto**: usa l'Ollama di un altro computer: `skai_remote.py`, avviato dal servizio utente
    `skai-remote.service`, ascolta su `127.0.0.1:11434` e passa ogni connessione a quel computer, così
    tutte le app continuano a funzionare senza modifiche. L'indirizzo è salvato in `~/.config/skai/remote.json`.
  - **Setup**: tutto ciò che installa la procedura guidata si può installare, sostituire o rimuovere
    qui, anche dopo che la procedura si è cancellata o se durante la procedura non c'era Internet: Ollama
    (installa, sostituisci con l'ultima versione, disinstalla tenendo o cancellando i modelli), i modelli
    di embedding e di visione, l'accesso a SKAI_ Memory (gruppo `skai`) e `skaifox-memory` (dall'ultima release di
    skaifox, oppure da un file del pacchetto senza Internet: `.deb` su Debian, `.pkg.tar.zst` su Arch;
    usa apt o pacman, quello che c'è nel sistema). Se Ollama manca, SKAI Manager si apre su questa scheda.
  - È anche nel launcher (e nel menu di Cinnamon): `skorpion-skai-manager.desktop`, installato in
    `~/.local/share/applications/`.
  - Tema chiaro e scuro condiviso con launcher, guida e sk_notes: se lo cambi in uno, cambia subito in
    ogni finestra aperta (anche nella procedura guidata).
  - Le scelte della scheda App vanno in `~/.config/skorpion-suite/settings.json` (con l'indirizzo di
    Ollama e il modello automatico, locale o sul PC remoto); le app le leggono ogni volta che usano SKAI.
    L'estensione di Firefox le riceve tramite `~/.mozilla/managed-storage/skai@skorpion.json`.
  - **Log**: l'ingranaggio in alto (o Ctrl + L), nello stesso punto della procedura guidata, apre il log
    in tempo reale di tutto quello che fa SKAI Manager: azioni, ogni comando con il suo output, richieste
    web, download, messaggi e risposte. La storia di ogni sessione resta in
    `~/.local/state/skai/manager.log`, accanto a `wizard.log` della procedura. Le password non vengono
    mai scritte.
- **Nomi dei modelli** (procedura guidata e SKAI Manager): mentre scrivi il nome di un modello, sotto il
  campo si apre un breve elenco dei modelli della libreria di Ollama più simili a quello che scrivi
  (l'elenco viene da ollama.com/library, scaricato una volta sola). Scegline uno con le frecce o con il
  mouse, poi Invio o un clic. Un modello con più di una versione (es. `llama3.2`: 1b, 3b) mostra sotto il
  campo un pulsante per versione, la dimensione in miliardi di parametri, come in Skorpion OS 4.0: clicca
  quella che vuoi (va bene anche un nome esatto come `qwen2.5:7b`). Poi la procedura guidata passa alla
  pagina successiva, SKAI Manager chiede se scaricarlo. Altrimenti dice *Model not
  found* o *No Internet connection* (anche quando l'elenco non si può mostrare).

Internet serve per installare Ollama e scaricare i modelli; dopo, SKAI funziona offline.

## File

| File | Cos'è |
|---|---|
| `wizard.py` | procedura guidata di SKAI (primo avvio) |
| `skai_manager.py` | SKAI Manager |
| `skai_remote.py` | l'inoltro usato da PC remoto |
| `skai_settings.py` | legge le scelte della scheda App e sceglie il modello; lo stesso file è copiato in ogni app SKAI in Python |
| `skai_vision.py` | installa, toglie e trova i modelli di visione e il loro motore; lo stesso file è copiato in sk_images |
| `SKAI_APPS.md` | cosa fa un'app per comparire nella scheda App e usare il modello scelto lì (in inglese) |
| `skcommon.py` | temi (un solo tema per tutte le app SKAI, seguito subito) e riconoscimento del desktop, lo stesso file di [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | la voce di SKAI Manager nel launcher e nel menu (va in `~/.local/share/applications/`) |

## Avvio a mano

```sh
python3 ~/.launcher/skai_manager.py
```

Servono Python 3, PySide6 e `requests`, già presenti in Skorpion OS.

## Licenza

GPL-3.0-or-later, vedi [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), fondatore e manutentore di Skorpion OS.
