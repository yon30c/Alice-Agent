"""Small operator CLI for inspecting and safely managing persisted work."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from .core import SQLiteStore


def _database_path(value: str | None) -> str:
    if value:
        return value
    configured = os.environ.get("ALICE_AGENT_DB")
    if configured:
        return configured
    return str(Path.home() / ".local" / "share" / "alice-agent" / "agent.db")


def _find_task(store: SQLiteStore, task_id: str):
    for objective in store.list_objectives():
        for task in store.get_tasks(str(objective["id"])):
            if task.id == task_id:
                return task, store.get_task_statuses(task.objective_id)[task.id]
    raise KeyError(task_id)


def _print_objectives(store: SQLiteStore) -> None:
    objectives = store.list_objectives()
    if not objectives:
        print("No objectives found.")
        return
    for item in objectives:
        counts = ", ".join(
            f"{key}={value}" for key, value in sorted(item["task_statuses"].items())
        ) or "no tasks"
        print(
            f'{item["id"]}  [{item["status"]}]  {item["title"]} '
            f'({item["task_count"]} tasks; {counts})'
        )


def _print_objective(store: SQLiteStore, objective_id: str) -> None:
    summary = next(
        (item for item in store.list_objectives() if item["id"] == objective_id),
        None,
    )
    if summary is None:
        raise KeyError(objective_id)
    tasks = store.get_tasks(objective_id)
    statuses = store.get_task_statuses(objective_id)
    by_parent: dict[str | None, list] = {}
    for task in tasks:
        by_parent.setdefault(task.parent_id, []).append(task)

    print(f'{summary["title"]} [{summary["status"]}]')
    print(f'ID: {objective_id}')
    print(f'Description: {summary["description"]}')
    print("Tasks:")
    def render(parent_id: str | None, depth: int = 0) -> None:
        for task in by_parent.get(parent_id, []):
            dependencies = (
                f' <- depends on: {", ".join(task.dependencies)}'
                if task.dependencies else ""
            )
            print(
                f'{"  " * depth}- [{statuses[task.id]}] {task.title} '
                f'({task.id}){dependencies}'
            )
            render(task.id, depth + 1)
    render(None)
    print("Recent events:")
    events = store.get_events(objective_id)
    for event in events[-10:]:
        target = f' task={event["task_id"]}' if event["task_id"] else ""
        print(f'  {event["created_at"]} {event["event_type"]}{target}')


def _print_task(store: SQLiteStore, task_id: str) -> None:
    task, status = _find_task(store, task_id)
    print(f"{task.title} [{status}]")
    print(f"ID: {task.id}")
    print(f"Objective: {task.objective_id}")
    print(f"Description: {task.description}")
    print(f"Parent: {task.parent_id or '-'}")
    print(f"Dependencies: {', '.join(task.dependencies) or '-'}")
    print("Acceptance criteria:")
    for criterion in task.acceptance_criteria:
        print(f"  - {criterion}")
    print("Attempts:")
    attempts = store.get_attempts(task_id)
    if not attempts:
        print("  none")
    for attempt in attempts:
        print(
            f"  #{attempt.number} [{attempt.status}] {attempt.id} "
            f"error={attempt.error_category or '-'}"
        )
        if attempt.error_message:
            print(f"    {attempt.error_message}")
    print("Side-effecting tool invocations:")
    invocations = store.get_tool_invocations(task_id)
    if not invocations:
        print("  none")
    for invocation in invocations:
        print(
            f"  [{invocation.status}] {invocation.tool_name} "
            f"id={invocation.id}"
        )
        print(f"    args: {invocation.arguments}")
        if invocation.error_message:
            print(f"    note/error: {invocation.error_message}")
        if invocation.output is not None:
            print(f"    output: {invocation.output}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="alice-agent")
    parser.add_argument(
        "--db", help="SQLite database path (or set ALICE_AGENT_DB)"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List objectives and their derived status")

    show = commands.add_parser("show", help="Show an objective and its task tree")
    show.add_argument("objective_id")

    task = commands.add_parser("task", help="Show task attempts and tool actions")
    task.add_argument("task_id")

    reconcile = commands.add_parser(
        "reconcile", help="Record the verified outcome of an unknown tool action"
    )
    reconcile.add_argument("invocation_id")
    reconcile.add_argument("--outcome", choices=("succeeded", "failed"), required=True)
    reconcile.add_argument("--note", required=True)
    reconcile.add_argument(
        "--output",
        help="JSON output, required only when outcome is succeeded and output is known",
    )

    resume = commands.add_parser(
        "resume", help="Return a fully reconciled blocked task to pending"
    )
    resume.add_argument("task_id")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = SQLiteStore(_database_path(args.db))
    try:
        if args.command == "list":
            _print_objectives(store)
        elif args.command == "show":
            _print_objective(store, args.objective_id)
        elif args.command == "task":
            _print_task(store, args.task_id)
        elif args.command == "reconcile":
            output = None
            if args.output is not None:
                output = json.loads(args.output)
            if args.outcome == "failed" and args.output is not None:
                raise ValueError("--output cannot be used with --outcome failed")
            store.reconcile_tool_invocation(
                args.invocation_id,
                outcome=args.outcome,
                note=args.note,
                output=output,
            )
            print(f"Reconciled invocation {args.invocation_id} as {args.outcome}.")
        elif args.command == "resume":
            store.resume_blocked_task(args.task_id)
            print(f"Task {args.task_id} returned to pending.")
        return 0
    except (KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
