import argparse
import csv
import logging
import os
from datetime import datetime
from pathlib import Path

import pandas as pd
from azure.data.tables import TableClient, UpdateMode


logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

CONNECTION_STRING_ENV = "AZURE_STORAGE_CONNECTION_STRING"
TABLE_NAMES = {
    "DEV": "pagopadweuafmsaissuerrangetable",
    "UAT": "pagopauweuafmsaissuerrangetable",
    "PROD": "pagopapweuafmsaissuerrangetable",
}
DEFAULT_ENV = "UAT"
DEFAULT_CSV_PATH = Path(__file__).with_name("bin_to_migrate.csv")
REQUIRED_COLUMNS = ("BIN", "ABI_FROM", "ABI_TO")


def backup_table_to_csv(table_client, table_name):
    """Esporta tutte le entità della tabella prima di qualsiasi modifica."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file_path = f"backup_{table_name}_{timestamp}.csv"
    logging.info("Inizio creazione del backup locale della tabella...")

    try:
        entities = list(table_client.list_entities())
        if not entities:
            logging.info("La tabella è vuota. Nessun dato esportato nel backup.")
            return True

        pd.DataFrame(entities).to_csv(backup_file_path, index=False)
        logging.info(
            "Backup completato: %s (Totale righe: %s)",
            backup_file_path,
            len(entities),
        )
        return True
    except Exception as error:
        logging.error("Errore critico durante il backup della tabella: %s", error)
        return False


def _odata_string(value):
    return str(value).replace("'", "''")


def _entity_identity(entity):
    return entity.get("PartitionKey"), entity.get("RowKey")


def _entity_summary(entity):
    return {
        "partition_key": entity.get("PartitionKey", ""),
        "row_key": entity.get("RowKey", ""),
        "low_range": entity.get("LOW_RANGE", ""),
        "high_range": entity.get("HIGH_RANGE", ""),
        "abi": entity.get("ABI", ""),
    }


def _new_report():
    return {
        "updated": [],
        "abi_mismatches": [],
        "not_found": [],
        "ambiguous": [],
        "range_events": [],
        "errors": [],
    }


def process_migrations(table_client, rows):
    """Valida e trasferisce le righe specificate, limitando l'update alla loro entità."""
    report = _new_report()

    for row_number, row in enumerate(rows, start=2):
        bin_value = (row.get("BIN") or "").strip()
        abi_from = (row.get("ABI_FROM") or "").strip()
        abi_to = (row.get("ABI_TO") or "").strip()

        if not bin_value and not abi_from and not abi_to:
            continue
        if (
            not bin_value
            or not abi_from
            or not abi_to
            or not bin_value.isdigit()
            or len(bin_value) > 19
        ):
            message = "BIN, ABI_FROM e ABI_TO sono obbligatori; BIN deve contenere al massimo 19 cifre."
            report["errors"].append({"row": row_number, "bin": bin_value, "message": message})
            logging.error("Riga CSV %s non valida: %s", row_number, message)
            continue

        entity_filter = "PartitionKey eq '{}'".format(_odata_string(bin_value))
        try:
            source_entities = list(table_client.query_entities(query_filter=entity_filter))
        except Exception as error:
            message = "Errore nella ricerca dell'entità sorgente: {}".format(error)
            report["errors"].append({"row": row_number, "bin": bin_value, "message": message})
            logging.error("BIN %s: %s", bin_value, message)
            continue

        if not source_entities:
            report["not_found"].append(
                {"bin": bin_value, "expected_abi": abi_from, "partition_key": bin_value}
            )
            continue
        if len(source_entities) != 1:
            report["ambiguous"].append(
                {
                    "bin": bin_value,
                    "entities": [_entity_summary(entity) for entity in source_entities],
                }
            )
            continue

        source_entity = source_entities[0]
        actual_abi = str(source_entity.get("ABI", "")).strip()
        if actual_abi != abi_from:
            report["abi_mismatches"].append(
                {
                    "bin": bin_value,
                    "expected_abi": abi_from,
                    "actual_abi": actual_abi,
                    "partition_key": source_entity.get("PartitionKey", ""),
                    "row_key": source_entity.get("RowKey", ""),
                }
            )
            continue

        padded_bin = bin_value.ljust(19, "0")
        range_filter = "LOW_RANGE le '{}' and HIGH_RANGE ge '{}'".format(
            _odata_string(padded_bin),
            _odata_string(padded_bin),
        )
        try:
            range_entities = list(table_client.query_entities(query_filter=range_filter))
        except Exception as error:
            message = "Errore nella verifica dei range: {}".format(error)
            report["errors"].append({"row": row_number, "bin": bin_value, "message": message})
            logging.error("BIN %s: %s", bin_value, message)
            continue

        source_identity = _entity_identity(source_entity)
        source_in_range = any(
            _entity_identity(entity) == source_identity for entity in range_entities
        )
        additional_entities = [
            _entity_summary(entity)
            for entity in range_entities
            if _entity_identity(entity) != source_identity
        ]
        if not source_in_range or additional_entities:
            report["range_events"].append(
                {
                    "bin": bin_value,
                    "padded_bin": padded_bin,
                    "source": _entity_summary(source_entity),
                    "source_in_range": source_in_range,
                    "additional_entities": additional_entities,
                }
            )

        try:
            table_client.update_entity(
                entity={
                    "PartitionKey": source_entity["PartitionKey"],
                    "RowKey": source_entity["RowKey"],
                    "ABI": abi_to,
                },
                mode=UpdateMode.MERGE,
            )
            report["updated"].append(
                {
                    "bin": bin_value,
                    "partition_key": source_entity["PartitionKey"],
                    "row_key": source_entity["RowKey"],
                    "abi_from": abi_from,
                    "abi_to": abi_to,
                }
            )
        except Exception as error:
            message = "Errore durante l'aggiornamento dell'entità: {}".format(error)
            report["errors"].append({"row": row_number, "bin": bin_value, "message": message})
            logging.error("BIN %s: %s", bin_value, message)

    return report


def print_report(report):
    print("\n=== Report migrazione BIN ===")
    print("Record aggiornati correttamente: {}".format(len(report["updated"])))
    for item in report["updated"]:
        print(
            "  BIN {bin}: ABI {abi_from} -> {abi_to} "
            "(PartitionKey={partition_key}, RowKey={row_key})".format(**item)
        )

    print("\nBIN non trovati: {}".format(len(report["not_found"])))
    for item in report["not_found"]:
        print(
            "  BIN {bin}: PartitionKey assente (ABI_FROM atteso {expected_abi})".format(**item)
        )

    print("\nABI_FROM non coincidente: {}".format(len(report["abi_mismatches"])))
    for item in report["abi_mismatches"]:
        print(
            "  BIN {bin}: atteso {expected_abi}, trovato {actual_abi!r} "
            "(PartitionKey={partition_key}, RowKey={row_key})".format(**item)
        )

    print("\nPartitionKey ambigue, non aggiornate: {}".format(len(report["ambiguous"])))
    for item in report["ambiguous"]:
        print("  BIN {}: {}".format(item["bin"], item["entities"]))

    print("\nEventi di range: {}".format(len(report["range_events"])))
    for item in report["range_events"]:
        print(
            "  BIN {bin} (padding {padded_bin}): range della riga aggiornata "
            "contiene il BIN = {source_in_range}".format(**item)
        )
        for additional in item["additional_entities"]:
            print(
                "    Record aggiuntivo: PartitionKey={partition_key}, RowKey={row_key}, "
                "range=[{low_range}, {high_range}], ABI={abi}".format(**additional)
            )
        if not item["additional_entities"]:
            print("    Nessun altro record contiene il BIN nel proprio range.")

    print("\nErrori: {}".format(len(report["errors"])))
    for item in report["errors"]:
        print("  Riga CSV {row}, BIN {bin}: {message}".format(**item))


def read_migrations(csv_path):
    with open(csv_path, newline="", encoding="utf-8-sig") as csv_file:
        reader = csv.DictReader(csv_file, delimiter=";")
        if not reader.fieldnames or any(
            column not in reader.fieldnames for column in REQUIRED_COLUMNS
        ):
            raise ValueError(
                "Il CSV deve contenere le colonne: {}".format(", ".join(REQUIRED_COLUMNS))
            )
        return list(reader)


def main():
    parser = argparse.ArgumentParser(
        description="Trasferisce BIN tra PSP in Azure Table Storage."
    )
    parser.add_argument(
        "csv_file",
        nargs="?",
        default=str(DEFAULT_CSV_PATH),
        help="CSV con le colonne BIN;ABI_FROM;ABI_TO (default: bin_to_migrate.csv)",
    )
    parser.add_argument(
        "--env",
        type=str.upper,
        choices=TABLE_NAMES,
        default=DEFAULT_ENV,
        help="Ambiente target: DEV, UAT o PROD, case-insensitive (default: UAT)",
    )
    args = parser.parse_args()
    table_name = TABLE_NAMES[args.env]
    logging.info("Ambiente: %s - Tabella: %s", args.env, table_name)

    connection_string = os.environ.get(CONNECTION_STRING_ENV)
    if not connection_string:
        logging.error("La variabile d'ambiente %s non è impostata.", CONNECTION_STRING_ENV)
        return 1

    try:
        table_client = TableClient.from_connection_string(
            conn_str=connection_string,
            table_name=table_name,
        )
    except Exception as error:
        logging.error("Errore durante la connessione ad Azure Table Storage: %s", error)
        return 1

    if not backup_table_to_csv(table_client, table_name):
        logging.error("Processo interrotto: impossibile procedere senza un backup valido.")
        return 1

    try:
        rows = read_migrations(args.csv_file)
    except (OSError, UnicodeError, csv.Error, ValueError) as error:
        logging.error("Errore durante la lettura del CSV %s: %s", args.csv_file, error)
        return 1

    report = process_migrations(table_client, rows)
    print_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
