# skai_manager: procedura guidata di SKAI e SKAI Manager

Il centro di controllo di **SKAI**, l'IA locale di [Skorpion OS](https://github.com/Endrx2008/skorpion_os):
la procedura guidata che parte al primo avvio e SKAI Manager per tutto il resto.
*English: [README.md](README.md).*

## In Skorpion OS

Scarica `skai-manager_<versione>_all.deb` dall'[ultima release](https://github.com/Endrx2008/skai_manager/releases/latest), poi:

```sh
sudo apt install ./skai-manager_*_all.deb
```

In uno Skorpion OS che ha ancora i programmi di SKAI come file in `~/.launcher/`, esegui poi una volta
`skorpion-use-packages` (senza sudo): le scorciatoie restano come sono e aprono i programmi dei pacchetti. Dei file
vecchi resta una copia.

- **Procedura guidata di SKAI** (`wizard.py`, tutte le edizioni): parte al primo accesso di ogni utente e installa, la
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
    (l'IA di un altro PC sulla stessa rete, poi la configurazione va avanti come al solito);
    l'avviso sparisce con *Refresh* e torna con *Check again*. *Don't install SKAI* rimuove la
    procedura senza installare nulla: se cambi idea, SKAI Manager installa tutto quello che installa la
    procedura. La procedura non resta mai per il login successivo: chiudere la sua finestra (Alt + F4)
    fa la stessa domanda, e durante l'installazione non è possibile.
  - **Prima pagina** (solo con Internet): *Choose and install*; *Use the OS without AI*, che spiega che SKAI Manager (nel launcher, nella guida o
    con Alt + F9) può installare tutto più avanti, poi chiude la procedura (Cancel o Esc tornano indietro).
  - **Uno sguardo al computer**: Colibrì viene scaricato per questo utente (circa 125 MB, senza password) e misura
    memoria, processore, scheda grafica e disco. Niente di tutto questo esce dal computer.
  - **Modello di testo**: il modello con cui parlano le app. La prima scheda, **AI of another PC**, non installa
    nulla e collega questo computer all'IA di un altro, come PC remoto di SKAI Manager; poi i modelli che lo scan di
    Colibrì ha scelto per questo computer, con quello *consigliato* già selezionato. Sotto le schede, sempre in
    vista, una ricerca trova altri modelli su Hugging Face (vedi *Cercare un modello* più sotto).
  - **Modelli secondari**: modelli in più, facoltativi: i modelli di embedding di SKAI Manager
    (ricerca per significato), con EmbeddingGemma preselezionato, oppure nessuno; e il modello di visione con cui la galleria
    [sk_images](https://github.com/Endrx2008/sk_images) trova le foto per quello che mostrano: SigLIP 2
    (1,5 GB, con i pacchetti ONNX Runtime e NumPy che gli servono), oppure nessuno.
  - **Riepilogo**, con il controllo dello spazio su disco, poi un'unica schermata di installazione con
    una barra di avanzamento per passo: il servizio di Colibrì, i modelli e le app SKAI: l'utente entra nel
    gruppo `skai` (password di sudo; le app possono scrivere in SKAI_ Memory dal login successivo),
    `skaifox-memory` (l'host della memoria di SKAI per Firefox, dal repository apt di Skorpion OS) se c'è
    Firefox.
  - **Log**: l'ingranaggio in alto (o Ctrl + L) apre un pannello con il log in tempo reale di tutto
    quello che fa la procedura: pagine e scelte, ogni comando con il suo output, le richieste web, ogni
    passo dell'installazione. È salvato anche in `~/.local/state/skai/wizard.log`, che resta dopo che la
    procedura è finita. Le password (sudo e Wi-Fi) non vengono mai scritte: né nel pannello né
    nel file.

  Finita la configurazione non si apre più (`~/.config/skorpion-suite/wizard-done`); fino ad allora SKAI Manager
  propone solo di avviarla.
- **SKAI Manager** (`skai_manager.py`, **Alt + F9**, tutte le edizioni):
  - **App**: ogni app Skorpion che usa SKAI compare qui da sola (vedi [SKAI_APPS.md](SKAI_APPS.md), in
    inglese). Accendi o spegni SKAI per tutte le app insieme o per una sola, e scegli il modello di ogni
    app: il modello di chat e, per le app che cercano per significato (sk_notes), il modello di embedding
    oppure nessuno. **Automatico** (il valore iniziale) è il modello installato con più parametri, come prima.
  - **Modelli**: scarica uno dei modelli che Colibrì ha scelto per questo computer (*Scan again* se cambi memoria o
    scheda grafica), un modello di embedding o un modello di Hugging Face, e rimuove i modelli. Per ogni
    modello installato dice se è di chat o di embedding e quali app lo usano.
    C'è anche il modello di visione (SigLIP 2): lo scaricano solo la procedura guidata e SKAI Manager, mai la galleria.
    I modelli di visione di prima (Qwen 3.5, Gemma 4, Mirage), se ci sono, si tolgono con un pulsante.
  - **Acceso / Spento**: ferma o avvia il motore dell'IA (`skai-engine.service`) e, separatamente, il **modello di
    visione**, che non dipende dal motore e gira solo mentre la galleria ha foto da guardare o cerca.
  - **PC remoto**: usa l'IA di un altro computer: `skai_remote.py`, avviato dal servizio utente
    `skai-remote.service`, ascolta su `127.0.0.1:11434` e passa ogni connessione a quel computer, così
    tutte le app continuano a funzionare senza modifiche. L'indirizzo è salvato in `~/.config/skai/remote.json`.
    Sull'altro computer un interruttore nella stessa scheda permette ai PC della rete di usare la sua IA (all'inizio
    è spento; niente password né cifratura: solo su una rete di cui ti fidi).
  - **Setup**: tutto ciò che installa la procedura guidata si può installare, sostituire o rimuovere
    qui, anche dopo che la procedura è finita o se durante la procedura non c'era Internet: Colibrì
    (installa, reinstalla o aggiorna, disinstalla tenendo o cancellando i modelli), i modelli
    di embedding e di visione, l'accesso a SKAI_ Memory (gruppo `skai`) e `skaifox-memory` (dal repository apt di Skorpion OS, su Arch
    dall'ultima release di skaifox, oppure da un file del pacchetto senza Internet: `.deb` su Debian, `.pkg.tar.zst` su Arch;
    usa apt o pacman, quello che c'è nel sistema). Se Colibrì manca, SKAI Manager si apre su questa scheda.
  - È anche nel launcher (e nel menu di Cinnamon): `skorpion-skai-manager.desktop`, installato in
    `~/.local/share/applications/`.
  - Tema chiaro e scuro condiviso con launcher, guida e sk_notes: se lo cambi in uno, cambia subito in
    ogni finestra aperta (anche nella procedura guidata).
  - Le scelte della scheda App vanno in `~/.config/skorpion-suite/settings.json`; le app le leggono ogni volta che usano SKAI.
    L'estensione di Firefox le riceve tramite `~/.mozilla/managed-storage/skai@skorpion.json`.
  - **Log**: l'ingranaggio in alto (o Ctrl + L), nello stesso punto della procedura guidata, apre il log
    in tempo reale di tutto quello che fa SKAI Manager: azioni, ogni comando con il suo output, richieste
    web, download, messaggi e risposte. La storia di ogni sessione resta in
    `~/.local/state/skai/manager.log`, accanto a `wizard.log` della procedura. Le password non vengono
    mai scritte.
- **Cercare un modello** (procedura guidata e SKAI Manager): un attimo dopo che smetti di scrivere, il campo elenca i
  modelli di Hugging Face che Colibrì sa usare: file GGUF, un'architettura che conosce, nessuna richiesta di accesso,
  niente modelli di embedding; quelli troppo grandi per questo computer sono in fondo. Scegline uno e le sue versioni
  compaiono sotto il campo con la dimensione: ★ indica la più adatta a questo computer, quelle che non ci stanno non si
  possono cliccare. SKAI non controlla questi modelli: li pubblicano i loro autori.

## Il motore dell'IA

`skai_engine.py` risponde su `localhost:11434` a tutte le app SKAI. È un servizio dell'utente
(`skai-engine.service`), quindi installarlo, accenderlo, spegnerlo e aggiungere modelli non chiede password.

- I modelli che parlano girano in [Colibrì](https://github.com/JustVugg/colibri), uno alla volta; quelli di embedding in
  [llama.cpp](https://github.com/ggml-org/llama.cpp), perché Colibrì non ne ha. Partono alla prima richiesta e liberano
  la memoria dopo cinque minuti senza richieste.
- Programmi e modelli stanno in `~/.local/share/skai/`. I due programmi hanno una versione fissa, e ogni download è
  controllato con il suo SHA-256.
- Il modello consigliato è quello scelto da Colibrì, tranne in un caso: se quel modello andasse letto dal disco a meno di
  una parola al secondo, SKAI consiglia il più capace fra quelli che stanno in memoria.
- Serve un processore Intel o AMD a 64 bit con AVX2, FMA e BMI2 (Intel dal 2013, AMD dal 2015) oppure ARM a 64 bit. Su uno
  più vecchio SKAI può usare l'IA di un altro PC.
- I siti web non possono usarlo: solo i programmi, le estensioni del browser e le pagine di questo computer.

Internet serve per installare Colibrì e scaricare i modelli; dopo, SKAI funziona offline.

## File

| File | Cos'è |
|---|---|
| `wizard.py` | procedura guidata di SKAI (primo avvio) |
| `skai_manager.py` | SKAI Manager |
| `skai_engine.py` | installa il motore dell'IA, cerca e scarica i modelli, ed è il servizio con cui parlano le app |
| `skai_colibri.py` | quello che il motore chiede a Colibrì: lo scan del computer, le versioni di un modello |
| `skai_remote.py` | l'inoltro usato da PC remoto |
| `skai_settings.py` | legge le scelte della scheda App e sceglie il modello; lo stesso file è copiato in ogni app SKAI in Python |
| `skai_vision.py` | installa, toglie e trova il modello di visione (SigLIP 2) |
| `SKAI_APPS.md` | cosa fa un'app per comparire nella scheda App e usare il modello scelto lì (in inglese) |
| `skcommon.py` | temi (un solo tema per tutte le app SKAI, seguito subito) e riconoscimento del desktop, lo stesso file di [launcher](https://github.com/Endrx2008/launcher) |
| `skorpion-skai-manager.desktop` | la voce di SKAI Manager nel launcher e nel menu |

## Avvio a mano

```sh
python3 skai_manager.py      # oppure wizard.py
sh tools/build_deb.sh        # → dist/skai-manager_<versione>_all.deb
```

Servono Python 3, PySide6 e `requests`, già presenti in Skorpion OS.

## Licenza

GPL-3.0-or-later, vedi [LICENSE](LICENSE). © 2026 Enrico Miot (EndrX), fondatore e manutentore di Skorpion OS.
