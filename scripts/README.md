# 🏦 Azure Table Storage - BIN Range Manager

![Python Version](https://img.shields.io/badge/python-3.7%2B-blue)
![Azure](https://img.shields.io/badge/Azure-Table_Storage-0078D4?logo=microsoft-azure)
![Pandas](https://img.shields.io/badge/pandas-data_manipulation-150458?logo=pandas)

Questi script gestiscono i record BIN della tabella Azure Table Storage
`pagopadweuafmsaissuerrangetable`. Prima di ogni operazione di scrittura viene
esportata localmente una copia completa della tabella in un file
`backup_<nome_tabella>_<timestamp>.csv`. Se il backup fallisce, lo script
interrompe l'operazione.

## Prerequisiti

- Python 3.7 o successivo
- Accesso alla tabella Azure Table Storage
- Dipendenze Python:

```bash
python3 -m pip install -r requirements.txt
```

`openpyxl` serve per leggere l'Excel usato da `add_bin.py`.

## Configurazione delle credenziali

Impostare la connection string nella variabile d'ambiente
`AZURE_STORAGE_CONNECTION_STRING` prima di avviare uno dei due script. Non
inserire la connection string nei file Python.

macOS/Linux:

```bash
export AZURE_STORAGE_CONNECTION_STRING='DefaultEndpointsProtocol=...'
```

PowerShell:

```powershell
$env:AZURE_STORAGE_CONNECTION_STRING = "DefaultEndpointsProtocol=..."
```

La variabile deve essere impostata nella stessa sessione/shell da cui viene
eseguito lo script.

## Aggiungere BIN: `add_bin.py`

Preparare un file Excel con le colonne `BIN`, `ABI`, `CIRCUIT`, `HIGH_RANGE`,
`LOW_RANGE` e `PRODUCT_CATEGORY`. Lo script legge tutti i valori come stringhe,
applica il padding dei range fino a 19 caratteri e non inserisce un BIN già
incluso in un range esistente. Per `PRODUCT_CATEGORY` conserva il testo prima
di un eventuale trattino.

Parametri opzionali:

| Parametro        | Descrizione                                                  | Default                           |
|------------------|--------------------------------------------------------------|-----------------------------------|
| `--excel-file`   | Percorso del file Excel di input                             | `input_file.xlsx`                 |
| `--table-name`   | Nome della tabella Azure Table Storage                       | `pagopauweuafmsaissuerrangetable` |
| `--update`       | Modalità sostituzione (vedi sotto)                           | disattivo                         |

Eseguire dalla directory `scripts/`:

```bash
cd scripts
python3 add_bin.py
python3 add_bin.py --excel-file /percorso/al/file.xlsx --table-name pagopadweuafmsaissuerrangetable
```

### Modalità `--update`

Senza `--update` lo script aggiunge soltanto i BIN non ancora presenti. Con
`--update` si sostituiscono i dati degli ABI presenti nel file: dopo il backup e
la lettura dell'Excel, lo script calcola gli ABI distinti della colonna `ABI` ed
elimina dalla tabella tutti i record con quegli ABI, poi inserisce le righe del
file. Se l'eliminazione fallisce per un ABI, il processo si interrompe prima di
qualsiasi inserimento.

```bash
python3 add_bin.py --update
```

## Trasferire BIN tra PSP: `migrate_bin.py`

Il CSV deve essere delimitato da `;` e contenere le colonne `BIN`, `ABI_FROM`
e `ABI_TO`. È possibile usare `scripts/bin_to_migrate.csv` come modello:

```csv
BIN;ABI_FROM;ABI_TO
402360;36081;07601
```

Il BIN è trattato come stringa per preservare eventuali zeri iniziali. Per
ogni riga, lo script:

1. Cerca il record con `PartitionKey` uguale al BIN. Se manca, se la chiave è
   ambigua (più record con la stessa `PartitionKey`) o se il campo `ABI` non
   coincide con `ABI_FROM`, non aggiorna il record e riporta l'evidenza.
2. Controlla se il BIN con padding a 19 cifre ricade nel range del record
   individuato e in eventuali altri record. Le anomalie e i record aggiuntivi
   che includono il BIN vengono riportati, ma non impediscono la migrazione.
3. Aggiorna esclusivamente il campo `ABI` della singola entità identificata da
   `PartitionKey` e `RowKey`, preservando `ISSUER_ID` e gli altri campi.

Esecuzione con il CSV predefinito:

```bash
cd scripts
python3 migrate_bin.py
```

Per specificare un altro CSV:

```bash
python3 migrate_bin.py /percorso/al/file.csv
```

L'ambiente target si seleziona con `--env` (valori `DEV`, `UAT`, `PROD`,
maiuscole o minuscole). Se omesso, viene usato `UAT`:

| Ambiente | Tabella                           |
|----------|-----------------------------------|
| `DEV`    | `pagopadweuafmsaissuerrangetable` |
| `UAT`    | `pagopauweuafmsaissuerrangetable` |
| `PROD`   | `pagopapweuafmsaissuerrangetable` |

```bash
python3 migrate_bin.py --env prod
python3 migrate_bin.py /percorso/al/file.csv --env DEV
```

La connection string in `AZURE_STORAGE_CONNECTION_STRING` deve riferirsi allo
storage account dello stesso ambiente.

Al termine viene stampato un report con le entità aggiornate, i BIN non
trovati, le discrepanze `ABI_FROM`, le chiavi ambigue, le anomalie di range
(compresi i record aggiuntivi che contengono il BIN) e gli errori riscontrati.
In caso di errore nella lettura del CSV, il report non viene prodotto e non
viene modificata alcuna entità.
