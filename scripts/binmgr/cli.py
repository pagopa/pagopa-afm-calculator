"""Command line interface.

Every modifying command follows the same flow (see ``_confirm`` and the ``cmd_*`` functions):

    connect -> read table snapshot -> PLAN (pure) -> print report
            -> errors? exit 2          (nothing written)
            -> --dry-run? exit 0       (nothing written)
            -> confirmation / --yes
            -> APPLY (backup first, then writes)

``main`` receives its collaborators (client factories, confirmation, TTY check) as
parameters so tests and future pipelines can inject them; the defaults use Azure and stdin.
"""
import argparse
import os
import sys
from collections.abc import Callable
from typing import Optional

from . import __version__, add, backup, cache, config, migrate, report, restore
from .backup import BackupError, BackupIntegrityError
from .config import EXIT_ABORTED, EXIT_ERROR, EXIT_INVALID_INPUT, EXIT_OK, ConfigError
from .model import Finding
from .tableio import read_snapshot


def _out(text: str = "") -> None:
    print(text, flush=True)


def _err(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="binmgr", description="Manage the AFM BIN table (Azure Table Storage).")
    parser.add_argument("--version", action="version", version="binmgr " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p, table=True, label=True, dry_run=True, yes=True):
        p.add_argument("--env", required=True, type=str.upper, choices=list(config.ENVIRONMENTS),
                       help="Target environment (DEV, UAT or PROD, case-insensitive). Always explicit: no default.")
        if table:
            p.add_argument("--table-name", help="Override the table name derived from --env")
            p.add_argument("--backup-container", default=config.DEFAULT_BACKUP_CONTAINER,
                           help="Blob container for backups (default: %(default)s)")
        if label:
            p.add_argument("--label", default="", help="Free-text description stored with the backup")
        if dry_run:
            p.add_argument("--dry-run", action="store_true", help="Validate and report only: write nothing")
        if yes:
            p.add_argument("--yes", action="store_true", help="Do not ask for confirmation (pipelines)")

    p = sub.add_parser("add", help="Insert BINs from an Excel file")
    common(p)
    p.add_argument("--excel-file", required=True, help="Excel file with the PSP's BINs")
    p.add_argument("--update", action="store_true", help="First delete every row of the ABIs present in the file")

    p = sub.add_parser("migrate", help="Move BINs from one ABI to another using a ';' CSV")
    common(p)
    p.add_argument("csv_file", help="CSV with columns BIN;ABI_FROM;ABI_TO")

    p = sub.add_parser("backup", help="Take a backup now")
    common(p, dry_run=False, yes=False)
    p.set_defaults(dry_run=False, yes=True)  # a backup never modifies the table: no confirmation needed

    p = sub.add_parser("backups", help="Backup utilities")
    bsub = p.add_subparsers(dest="backups_command", required=True)
    pl = bsub.add_parser("list", help="List backups, optionally within a date range")
    common(pl, label=False, dry_run=False, yes=False)
    pl.add_argument("--from", dest="from_", metavar="WHEN", help="Start (ISO 8601, UTC if no timezone)")
    pl.add_argument("--to", metavar="WHEN", help="End (ISO 8601; a date alone includes the whole day)")

    p = sub.add_parser("restore", help="Restore the whole table to a backup")
    common(p)
    p.add_argument("--backup", required=True,
                   help="Backup to restore: blob name or just the file name part (see 'backups list')")

    p = sub.add_parser("cache-refresh", help="Ask afm-calculator to reload its cache")
    common(p, table=False, label=False, dry_run=False)
    p.add_argument("--url", help="Override the cache refresh URL of the environment (e.g. a local instance)")
    return parser


# --------------------------------------------------------------------------- helpers
class _Context:
    """Everything a command needs: clients, names and the injected helpers."""

    def __init__(self, args, environ, table_factory, container_factory, confirm, is_tty):
        self.args, self.environ = args, environ
        self.table_name = config.table_name_for(args.env, getattr(args, "table_name", None))
        self._table_factory, self._container_factory = table_factory, container_factory
        self.confirm_fn, self.is_tty = confirm, is_tty
        self._table = self._container = None

    @property
    def connection_string(self) -> str:
        # Resolved lazily: commands that never touch Azure Storage (cache-refresh) must not need it.
        return config.get_connection_string(self.environ)

    @property
    def account(self) -> str:
        return config.account_name(self.connection_string)

    @property
    def table(self):
        if self._table is None:
            self._table = self._table_factory(self.connection_string, self.table_name)
        return self._table

    @property
    def container(self):
        if self._container is None:
            self._container = self._container_factory(self.connection_string, self.args.backup_container)
        return self._container


def _confirm(ctx: _Context, action: str, target_lines: Optional[list[str]] = None) -> Optional[int]:
    """Ask the operator. Returns None to proceed, otherwise the exit code to stop with.

    ``--yes`` skips the question. Without a TTY and without ``--yes`` we refuse instead of
    hanging or guessing, which is what a pipeline needs.
    """
    if ctx.args.yes:
        return None
    if not ctx.is_tty():
        _err("Refusing to modify data: no terminal available for confirmation. Use --yes in pipelines.")
        return EXIT_ERROR
    if target_lines is None:
        target_lines = ["environment: %s" % ctx.args.env, "table:       %s" % ctx.table_name,
                        "storage:     %s" % ctx.account]
    prompt = "About to %s\n%s\nProceed? [y/N] " % (action, "\n".join("  " + line for line in target_lines))
    return None if ctx.confirm_fn(prompt) else EXIT_ABORTED


def _print_outcome(findings: list[Finding]) -> int:
    if findings:
        _out(report.format_findings(findings))
    return EXIT_ERROR if any(f.level == "error" for f in findings) else EXIT_OK


def _code_prefix(error: Exception) -> str:
    code = getattr(error, "code", None)
    return "[%s] " % code if code else ""


# --------------------------------------------------------------------------- commands
def cmd_add(ctx: _Context) -> int:
    args = ctx.args
    try:
        rows = add.read_excel_rows(args.excel_file)
    except Exception as error:
        _err("[%s] Cannot read %s: %s" % (getattr(error, "code", "ADD-E01"), args.excel_file, error))
        return EXIT_INVALID_INPUT
    plan = add.plan_add(rows, read_snapshot(ctx.table), update=args.update)
    _out(report.format_add_plan(plan))
    if plan.has_errors:
        _err("Input is not valid: nothing was written.")
        return EXIT_INVALID_INPUT
    if args.dry_run:
        _out("\nDry run: nothing was written.")
        return EXIT_OK
    if plan.is_noop:
        _out("\nNothing to do.")
        return EXIT_OK
    stop = _confirm(ctx, "insert %d row(s)%s" % (len(plan.to_insert), " and delete %d row(s)" % len(plan.to_delete) if plan.to_delete else ""))
    if stop is not None:
        return stop
    findings = add.apply_add(ctx.table, ctx.container, ctx.table_name, plan, args.update, args.label,
                             source_file=os.path.basename(args.excel_file), announce=_out)
    return _print_outcome(findings)


def cmd_migrate(ctx: _Context) -> int:
    args = ctx.args
    try:
        rows = migrate.read_migration_rows(args.csv_file)
    except (OSError, UnicodeError, ValueError) as error:
        _err("[%s] Cannot read %s: %s" % (getattr(error, "code", "MIG-E01"), args.csv_file, error))
        return EXIT_INVALID_INPUT
    plan = migrate.plan_migrate(rows, read_snapshot(ctx.table))
    _out(report.format_migrate_plan(plan))
    if plan.has_errors:
        _err("Input is not valid: nothing was written.")
        return EXIT_INVALID_INPUT
    if args.dry_run:
        _out("\nDry run: nothing was written.")
        return EXIT_OK
    if plan.is_noop:
        _out("\nNothing to do.")
        return EXIT_OK
    stop = _confirm(ctx, "update the ABI of %d row(s)" % len(plan.updates))
    if stop is not None:
        return stop
    return _print_outcome(migrate.apply_migrate(
        ctx.table, ctx.container, ctx.table_name, plan, args.label,
        source_file=os.path.basename(args.csv_file), announce=_out))


def cmd_backup(ctx: _Context) -> int:
    info = backup.create_backup(ctx.table, ctx.container, ctx.table_name, "manual", ctx.args.label)
    _out("Backup created: %s (%d rows)" % (info.blob_name, info.row_count))
    return EXIT_OK


def cmd_backups_list(ctx: _Context) -> int:
    start = backup.parse_when(ctx.args.from_) if ctx.args.from_ else None
    end = backup.parse_when(ctx.args.to, end_of_day=True) if ctx.args.to else None
    _out(report.format_backups(backup.list_backups(ctx.container, ctx.table_name, start, end)))
    return EXIT_OK


def _find_backup(backups, table_name: str, name: str):
    for info in backups:
        if info.blob_name in (name, "%s/%s" % (table_name, name)):
            return info
    raise BackupError("No backup named %r (use 'backups list' to see the available ones)" % name, "RST-E01")


def cmd_restore(ctx: _Context) -> int:
    args = ctx.args
    backups = backup.list_backups(ctx.container, ctx.table_name)
    info = _find_backup(backups, ctx.table_name, args.backup)
    rows, findings = backup.download_backup(ctx.container, info)   # raises on corruption
    findings = list(findings) + restore.check_long_limit(rows) + restore.summarize_warnings(rows)
    diff = restore.compute_restore_diff(read_snapshot(ctx.table), rows)
    _out(report.format_restore_diff(diff, info, findings))
    if any(f.level == "error" for f in findings):
        _err("This backup cannot be restored: nothing was written.")
        return EXIT_INVALID_INPUT
    if args.dry_run:
        _out("\nDry run: nothing was written.")
        return EXIT_OK
    if diff.is_noop:
        _out("\nThe table already equals this backup. Nothing to do.")
        return EXIT_OK
    stop = _confirm(ctx, "RESTORE the whole table to backup %s (insert %d, replace %d, delete %d)"
                    % (info.blob_name, len(diff.to_insert), len(diff.to_replace), len(diff.to_delete)))
    if stop is not None:
        return stop
    restore.apply_restore(ctx.table, ctx.container, ctx.table_name, diff, args.label, announce=_out)
    problems = restore.verify_restore(ctx.table, rows)
    if problems:
        _out(report.format_findings(problems))
        return EXIT_ERROR
    _out("\nRestore completed and verified. The pre-restore backup was kept.")
    _out("Remember: AFM sees the change only after its cache expires. Run: binmgr cache-refresh --env %s" % args.env.lower())
    return EXIT_OK


def cmd_cache_refresh(ctx: _Context, http_opener=None) -> int:
    url, subscription_key = cache.resolve_cache_settings(ctx.args.env, ctx.args.url, ctx.environ)
    # The call goes to the URL, not to a table: show the URL (the environment is only a label here).
    stop = _confirm(ctx, "refresh the afm-calculator cache",
                    ["environment: %s" % ctx.args.env, "url:         %s" % url])
    if stop is not None:
        return stop
    kwargs = {"opener": http_opener} if http_opener else {}
    status = cache.refresh_cache(url, subscription_key, **kwargs)
    _out("Cache refresh requested (HTTP %d)." % status)
    return EXIT_OK


_COMMANDS = {
    "add": cmd_add, "migrate": cmd_migrate, "backup": cmd_backup,
    "restore": cmd_restore, "cache-refresh": cmd_cache_refresh,
}


def _default_table_factory(connection_string: str, table_name: str):
    from azure.data.tables import TableClient

    return TableClient.from_connection_string(conn_str=connection_string, table_name=table_name)


def _default_confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in ("y", "yes")


def main(argv: Optional[list[str]] = None, environ=os.environ,
         table_factory: Callable = _default_table_factory,
         container_factory: Callable = backup.get_container_client,
         confirm: Callable[[str], bool] = _default_confirm,
         is_tty: Callable[[], bool] = lambda: sys.stdin.isatty(),
         http_opener=None) -> int:
    """Run the CLI; returns the process exit code (see ``config.EXIT_*``)."""
    args = build_parser().parse_args(argv)
    try:
        ctx = _Context(args, environ, table_factory, container_factory, confirm, is_tty)
        if args.command == "backups":
            return cmd_backups_list(ctx)
        if args.command == "cache-refresh":
            return cmd_cache_refresh(ctx, http_opener)
        return _COMMANDS[args.command](ctx)
    except ConfigError as error:
        _err("Configuration error: %s" % error)
    except BackupIntegrityError as error:
        _err("%sBackup integrity check failed, nothing was written: %s" % (_code_prefix(error), error))
    except BackupError as error:
        _err("%sBackup error: %s" % (_code_prefix(error), error))
    except cache.CacheRefreshError as error:
        _err(str(error))
    except KeyboardInterrupt:
        _err("Interrupted.")
        return EXIT_ABORTED
    except Exception as error:  # Azure/network failures: report, never a traceback in pipelines
        _err("Unexpected error: %s: %s" % (type(error).__name__, error))
    return EXIT_ERROR
