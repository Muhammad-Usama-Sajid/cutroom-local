"""Cutroom on the command line (owner's command layer, section 1.6): the same commands as the menus and Auto Edit.

    python cutroom_cli.py run <project.cutroom> <plan.json> [--out <path>] [--dry-run] [--log <data-dir>]
    python cutroom_cli.py catalog [--format md|json] [--out <path>]
    python cutroom_cli.py validate <project.cutroom>
    python cutroom_cli.py summary <project.cutroom>
    python cutroom_cli.py probe <media file>
    python cutroom_cli.py selftest [--full] [--zip] [--only <command ids>]

run      applies a plan ([{"cmd": "clip.split", "args": {...}}, ...]) as one undo group, checks the result with the
         independent validator and saves to <name>.edited.cutroom (or --out); prints a JSON report. Exit code 0 when
         every step worked and the result is valid, 1 otherwise, 2 for usage errors.
catalog  writes the command catalog every AI model receives (Markdown or JSON, with its version hash).
validate checks a saved project with the independent validator.
summary  prints a project in words and ids (the open sequence as Auto Edit's model sees it, its media, its words);
         read only.
probe    prints what ffprobe says about a media file (kind, length, picture, sound); read only.
selftest runs the Self-Test (self_test.py): every command, preview against export, the interface; --full adds the
         golden projects and the performance budgets. Exit code 1 when anything failed.

    python cutroom_cli.py job <transcribe|find_shorts|export|watch_pass> <project.cutroom> [--set key=value ...]
                          [--data <data-dir>] [--time-cap <minutes>]
    python cutroom_cli.py connect-claude [--only code|desktop] [--root <folder>] [--read-only] [--log <data-dir>]
                          [--name cutroom] [--code-config <file>] [--desktop-config <file>]

job      runs one heavy job on this PC (headless.py), waiting for it: transcribe (Whisper, offline), find_shorts
         (--set make=3 makes the best three as new sequences), export (Export Media's starting values, to a NEW
         .mp4), watch_pass (--set file=<exported video>). Results are NEW files next to the project and a
         <project>.<kind>.json report; prints the result as JSON. Exit code 0 when it worked, 1 otherwise.
    python cutroom_cli.py skill <ai-video-editor|faceless-shorts|stream-clips> "<request>" [--video <file>]
                          [--style <style>] [--link <url> ...] [--count N] [--project <project.cutroom>]
                          [--data <data-dir>] [--source <zips folder>] [--model opus|sonnet] [--time-cap <minutes>]

skill    runs one of the Nafay 3D skills as it is, through Claude Code on this PC (skill_runner.py): the request is
         the topic (faceless-shorts, stream-clips) or the wishes for --video (ai-video-editor). Progress on stderr,
         the result as JSON (the MP4s, the tokens, "What Vidu used"). With --project the videos come in as new
         sequences in a NEW project file next to it. Exit code 0 when a video was made, 1 otherwise.
connect-claude
         adds Cutroom's MCP server (with --all: jobs, eyes, prompts) to Claude Code (~/.claude.json, user scope) and
         Claude Desktop (claude_desktop_config.json): it shows what it will write and writes only after "yes", keeps
         every other server, updates an existing Cutroom entry and keeps a backup of each file it changes.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


SERVER_SCRIPT = Path(__file__).resolve().with_name("mcp_server.py")
SERVER_NAME = "cutroom"
_VALUE_OPTIONS = ("--root", "--log", "--data", "--job-time-cap")  # The server options an update keeps.


def _slashes(path) -> str:
    return str(path).replace("\\", "/")


def _is_cutroom(entry) -> bool:
    """Whether a config entry starts this Cutroom's mcp_server.py."""
    if not isinstance(entry, dict):
        return False
    script = os.path.normcase(_slashes(SERVER_SCRIPT))
    return any(os.path.normcase(_slashes(item)) == script for item in entry.get("args") or [] if isinstance(item, str))


def server_args(old_args=(), *, root=None, read_only=None, log=None) -> list[str]:
    """mcp_server.py's arguments with the whole agent kit (--all): the options of ``old_args`` (an existing entry's)
    are kept unless a new value is given."""
    old = [str(item) for item in old_args or ()]
    script = os.path.normcase(_slashes(SERVER_SCRIPT))
    start = next((index + 1 for index, item in enumerate(old) if os.path.normcase(_slashes(item)) == script), len(old))
    rest, values, flags = old[start:], {}, set()
    index = 0
    while index < len(rest):
        item = rest[index]
        if item in _VALUE_OPTIONS and index + 1 < len(rest):
            values[item] = rest[index + 1]
            index += 2
            continue
        flags.add(item)
        index += 1
    if root is not None:
        values["--root"] = _slashes(Path(root).resolve())
    if log is not None:
        values["--log"] = _slashes(Path(log).resolve())
    if read_only is not None:
        flags.discard("--read-only")
        if read_only:
            flags.add("--read-only")
    args = [_slashes(SERVER_SCRIPT), "--all"] + (["--read-only"] if "--read-only" in flags else [])
    for option in _VALUE_OPTIONS:
        if option in values:
            args += [option, values[option]]
    return args


def plan_config(path: Path, kind: str, *, name: str = SERVER_NAME, python=None, root=None, read_only=None,
                log=None) -> dict:
    """What connect-claude would write into one config file (``kind`` "code": Claude Code's ~/.claude.json or a
    .mcp.json; "desktop": claude_desktop_config.json), without writing: {"path", "kind", "name", "before" (the
    entry now, or None), "entry", "data" (the whole new file), "others" (the other servers, kept), "changed"}.
    An existing entry is the one called ``name`` or any that starts this mcp_server.py (updated under its own
    name; its env and other fields stay). A file that is not valid JSON is refused (ValueError)."""
    path = Path(path)
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig") or "{}")
        except ValueError as error:
            raise ValueError(f"{path} is not valid JSON ({error}); nothing was written. Fix or move it first.") \
                from None
        if not isinstance(data, dict):
            raise ValueError(f"{path} does not hold a JSON object; nothing was written.")
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"\"mcpServers\" in {path} is not an object; nothing was written.")
    found = name if name in servers else next((key for key, value in servers.items() if _is_cutroom(value)), None)
    before = servers.get(found) if found else None
    entry = dict(before) if isinstance(before, dict) else {}
    if kind == "code":
        entry.setdefault("type", "stdio")
    entry["command"] = _slashes(Path(python or sys.executable))
    entry["args"] = server_args(entry.get("args") if before else (), root=root, read_only=read_only, log=log)
    key = found or name
    new_data = dict(data)
    new_data["mcpServers"] = {**servers, key: entry}
    return {"path": str(path), "kind": kind, "name": key, "before": before, "entry": entry, "data": new_data,
            "others": [other for other in servers if other != key], "changed": before != entry}


def desktop_config_candidates() -> list[Path]:
    """Claude Desktop's settings files on this PC: %APPDATA%\\Claude, the Store app's package folder and its
    Claude-Data folder (the newest first)."""
    found = []
    appdata, local = os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA")
    if appdata:
        found.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    if local:
        found += sorted((Path(local) / "Claude-Data").glob("*/claude_desktop_config.json"))
        store_app = "Claude_*/LocalCache/Roaming/Claude/claude_desktop_config.json"
        found += sorted((Path(local) / "Packages").glob(store_app))
    existing = [path for path in dict.fromkeys(found) if path.is_file()]
    return sorted(existing, key=lambda path: path.stat().st_mtime, reverse=True)


def connect_claude(targets, *, ask=None, say=print, python=None, root=None, read_only=None, log=None,
                   name: str = SERVER_NAME, clock=None) -> int:
    """Show what each target ((label, path, kind)) would get, ask once, and write only after "yes": every other
    server stays, an existing Cutroom entry is updated, and each file that existed is copied first to
    <file>.cutroom-backup-<time>. Returns 0 when written or nothing needed changing, 1 when the answer was not yes
    or nothing could be planned."""
    import shutil
    import time
    plans, failed = [], False
    for label, path, kind in targets:
        try:
            plan = plan_config(path, kind, name=name, python=python, root=root, read_only=read_only, log=log)
        except (OSError, ValueError) as error:
            say(f"{label}: {error}")
            failed = True
            continue
        plan["label"] = label
        if not plan["changed"]:
            say(f"{label} ({plan['path']}): the '{plan['name']}' server is already up to date.")
            continue
        verb = "update" if plan["before"] is not None else "add"
        say(f"{label} ({plan['path']}): it will {verb} the server '{plan['name']}'.")
        if plan["before"] is not None:
            say("  Now:  " + json.dumps(plan["before"], ensure_ascii=False))
        say("  New:  " + json.dumps(plan["entry"], ensure_ascii=False))
        say("  The other servers stay as they are: " + (", ".join(plan["others"]) or "(none)") + ".")
        if kind == "code":
            say("  (The same as: claude mcp add-json --scope user " + plan["name"] + " '"
                + json.dumps(plan["entry"], ensure_ascii=False) + "')")
        plans.append(plan)
    if not plans:
        return 1 if failed or not targets else 0
    if root is None and not any("--root" in plan["entry"]["args"] for plan in plans):
        say("Without --root the agent may open any project on this PC; --root <folder> keeps it in one folder.")
    try:
        answer = (ask or input)("Write these changes? Type yes to write them, anything else to stop: ")
    except EOFError:
        answer = ""
    if str(answer).strip().lower() not in ("yes", "y"):
        say("Nothing was written.")
        return 1
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(clock() if clock else None))
    for plan in plans:
        path = Path(plan["path"])
        if path.exists():
            backup, number = path.with_name(f"{path.name}.cutroom-backup-{stamp}"), 1
            while backup.exists():  # Never over an earlier backup.
                number += 1
                backup = path.with_name(f"{path.name}.cutroom-backup-{stamp}-{number}")
            shutil.copy2(path, backup)
            kept = f" (the old file is kept as {backup.name})"
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            kept = " (a new file)"
        temporary = path.with_name(path.name + ".cutroom-tmp")
        temporary.write_text(json.dumps(plan["data"], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        say(f"Written {path}{kept}.")
    say("Restart Claude Desktop, or run /mcp in Claude Code, to see Cutroom's tools and prompts.")
    return 1 if failed else 0


def _job_value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def run_job_command(args) -> int:
    """cutroom_cli.py job: one job here, waiting for it, with progress on stderr and the result on stdout."""
    import threading
    import headless
    from self_test import default_data_dir
    job_args = {"project": str(args.project)}
    for item in args.set or ():
        key, sep, value = item.partition("=")
        if not sep or not key:
            print(json.dumps({"ok": False, "error": f"--set takes key=value, not {item!r}"}, indent=1))
            return 2
        job_args[key.strip()] = _job_value(value)
    cancel = threading.Event()
    cap = (args.time_cap * 60) if args.time_cap else headless.JOB_TIME_CAP_S.get(args.kind, 3600)
    timer = threading.Timer(cap, cancel.set)
    timer.daemon = True
    timer.start()

    def progress(percent=None, words=None):
        if words or percent is not None:
            sys.stderr.write(f"{'' if percent is None else f'{percent:3d} % '}{words or ''}\n")
            sys.stderr.flush()
    try:
        result = headless.run_job(args.kind, job_args, data_dir=args.data or default_data_dir(), progress=progress,
                                  cancel=cancel)
    except headless.JobCancelled as error:
        print(json.dumps({"ok": False, "error": str(error) if not timer.finished.is_set()
                          else f"The job reached its time cap ({cap / 60:g} minutes)."}, indent=1))
        return 1
    except KeyboardInterrupt:
        cancel.set()
        print(json.dumps({"ok": False, "error": "Stopped."}, indent=1))
        return 1
    except Exception as error:  # noqa: BLE001 - reported as JSON, like run
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}, indent=1, ensure_ascii=False))
        return 1
    finally:
        timer.cancel()
    print(json.dumps(result, indent=1, ensure_ascii=False, default=str))
    return 0


def run_skill_command(args) -> int:
    """cutroom_cli.py skill: one Nafay 3D skill run through Claude Code (skill_runner), waiting for it."""
    import threading
    import skill_runner
    from self_test import default_data_dir
    data_dir = args.data or default_data_dir()
    cancel = threading.Event()
    options = {"data_dir": data_dir, "cancel": cancel, "model": args.model, "source": args.source,
               "progress": lambda line: (sys.stderr.write(f"{line}\n"), sys.stderr.flush())}
    if args.time_cap:
        options["timeout"] = args.time_cap * 60
    try:
        if args.name == "ai-video-editor":
            if not args.video:
                print(json.dumps({"ok": False, "error": "ai-video-editor needs --video <file>."}, indent=1))
                return 2
            result = skill_runner.video_edit(args.video, args.request, **options)
        elif args.name == "faceless-shorts":
            result = skill_runner.faceless_short(args.request, args.style or "", **options)
        else:
            result = skill_runner.stream_clips(args.request, args.link or (), args.count, **options)
    except KeyboardInterrupt:
        cancel.set()
        print(json.dumps({"ok": False, "error": "Stopped."}, indent=1))
        return 1
    except (skill_runner.SkillError, InterruptedError, ValueError, OSError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, indent=1, ensure_ascii=False))
        return 1
    except Exception as error:  # noqa: BLE001 - reported as JSON, like job
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}, indent=1, ensure_ascii=False))
        return 1
    report = {"ok": True, **result.as_dict()}
    if args.project:
        import headless
        from content_policy import ContentPolicy
        from project import Editor
        from project_store import load_project, save_new_project
        headless.configure(data_dir, learning=False, seed_templates=False)
        editor = Editor(load_project(args.project))
        skill_runner.import_result(editor, result, policy=ContentPolicy(default_data_dir()))
        if result.imported:
            out = headless.new_file(args.project.parent, args.project.stem, "skill", args.project.suffix)
            save_new_project(editor.project, out)
            report["project"] = str(out)
        report.update(imported=result.imported, left_out=result.left_out)
    report["used"] = result.used_lines()
    print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    return 0


def connect_command(args) -> int:
    targets = []
    if args.only in (None, "code"):
        path = args.code_config or Path.home() / ".claude.json"
        if path.exists() or args.code_config:
            targets.append(("Claude Code", path, "code"))
        else:
            print(f"Claude Code's settings file {path} was not found (is Claude Code installed?); pass "
                  "--code-config <file> to name it.")
    if args.only in (None, "desktop"):
        found = [args.desktop_config] if args.desktop_config else desktop_config_candidates()[:1]
        if found:
            targets.append(("Claude Desktop", found[0], "desktop"))
        else:
            print("Claude Desktop's claude_desktop_config.json was not found; pass --desktop-config <file> to name "
                  "it.")
    if not targets:
        return 1
    return connect_claude(targets, root=args.root, read_only=True if args.read_only else None, log=args.log,
                          name=args.name)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["selftest"]:  # Its own options: passed through to self_test.py.
        import self_test
        return self_test.main(argv[1:])
    if argv[:1] == ["job-worker"] and len(argv) == 2:  # The MCP server's job process (headless.subprocess_runner).
        import headless
        return headless.work_in_folder(argv[1])
    parser = argparse.ArgumentParser(prog="cutroom", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="apply a plan of commands to a project")
    run.add_argument("project", type=Path)
    run.add_argument("plan", type=Path)
    run.add_argument("--out", type=Path)
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--log", type=Path, help="data folder for the execution log and issue reports")
    catalog = commands.add_parser("catalog", help="write the command catalog")
    catalog.add_argument("--format", choices=("md", "json"), default="md")
    catalog.add_argument("--out", type=Path)
    validate = commands.add_parser("validate", help="check a project with the independent validator")
    validate.add_argument("project", type=Path)
    summary = commands.add_parser("summary", help="a project in words and ids (read only)")
    summary.add_argument("project", type=Path)
    probe = commands.add_parser("probe", help="what a media file holds (read only)")
    probe.add_argument("media", type=Path)
    job = commands.add_parser("job", help="run a heavy job (transcribe, find_shorts, export, watch_pass)")
    job.add_argument("kind", choices=("transcribe", "find_shorts", "export", "watch_pass"))
    job.add_argument("project", type=Path)
    job.add_argument("--set", action="append", metavar="KEY=VALUE", help="a job argument (JSON values allowed)")
    job.add_argument("--data", type=Path, help="Cutroom data folder (speech models, the video's AI mode)")
    job.add_argument("--time-cap", type=float, metavar="MINUTES", help="stop the job after this many minutes")
    skill = commands.add_parser("skill", help="run a Nafay 3D skill through Claude Code (skill_runner)")
    skill.add_argument("name", choices=("ai-video-editor", "faceless-shorts", "stream-clips"))
    skill.add_argument("request", help="the topic, or the wishes for --video")
    skill.add_argument("--video", type=Path, help="ai-video-editor: the video (a copy is edited)")
    skill.add_argument("--style", help="faceless-shorts: deep-dive, night-file, inside-out, stick-story, ...")
    skill.add_argument("--link", action="append", help="stream-clips: a stream's link (repeatable)")
    skill.add_argument("--count", type=int, default=1, help="stream-clips: how many clips (default 1)")
    skill.add_argument("--project", type=Path, help="bring the videos into a NEW copy of this project")
    skill.add_argument("--data", type=Path, help="Cutroom data folder (skills_work is made there)")
    skill.add_argument("--source", type=Path, help="the folder with the skills' zips")
    skill.add_argument("--model", default="opus", help="Claude Code's model (opus, sonnet, ...)")
    skill.add_argument("--time-cap", type=float, metavar="MINUTES", help="stop the run after this many minutes")
    connect = commands.add_parser("connect-claude", help="add Cutroom's MCP server to Claude Code / Claude Desktop")
    connect.add_argument("--only", choices=("code", "desktop"))
    connect.add_argument("--root", type=Path, help="the only folder the agent may use (recommended)")
    connect.add_argument("--read-only", action="store_true", help="the agent may look and try, never save")
    connect.add_argument("--log", type=Path, help="Cutroom data folder for the agent's execution log")
    connect.add_argument("--name", default=SERVER_NAME, help="the server's name in the config (default cutroom)")
    connect.add_argument("--code-config", type=Path, help="Claude Code's config file (default ~/.claude.json)")
    connect.add_argument("--desktop-config", type=Path, help="Claude Desktop's claude_desktop_config.json")
    args = parser.parse_args(argv)
    if args.command == "job":
        return run_job_command(args)
    if args.command == "skill":
        return run_skill_command(args)
    if args.command == "connect-claude":
        return connect_command(args)
    if args.command in ("summary", "probe"):  # Read only: no data folder, no content policy, no log.
        import headless
        try:
            report = headless.project_summary(args.project) if args.command == "summary" else headless.probe(args.media)
        except (OSError, ValueError) as error:
            print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}, indent=1))
            return 2
        print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
        return 0

    import command_catalog
    import command_layer
    command_catalog.install_commands()
    import headless
    from self_test import default_data_dir
    # The content policy applies to plans too (owner's addendum r3 section 8): files the app found held or blocked
    # cannot be placed by a plan either. Its verdict cache is the app's own (one per PC, in the default data
    # folder): --log only chooses where this run's log, issue reports and Vidu data go, so a plan run with --log
    # sees the same verdicts as the app (a cache read from the log folder was empty and let blocked files through).
    # Vidu's rule.* and memory.* commands (step 10) and the template.* commands (step 11) reach the data of that
    # folder as the app's do (headless.configure, shared with the MCP server).
    data_dir = getattr(args, "log", None) or default_data_dir()
    headless.configure(data_dir)
    if args.command == "catalog":
        data = command_catalog.full_catalog()
        text = json.dumps(data, indent=1, ensure_ascii=False) if args.format == "json" else command_catalog.catalog_markdown(data)
        if args.out:
            args.out.write_text(text, encoding="utf-8")
            print(f"Written {args.out} ({len(data['commands'])} commands, version {data['version']})")
        else:
            sys.stdout.write(text)
        return 0
    if args.command == "validate":
        from project_store import load_project
        from project_validator import check
        violations = [str(v) for v in check(load_project(args.project))]
        print(json.dumps({"project": str(args.project), "ok": not violations, "violations": violations}, indent=1))
        return 0 if not violations else 1
    from headless import run_plan
    log = None
    if args.log:
        from command_log import CommandLog
        log = CommandLog(args.log)
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        # An explicit --out may replace its file (the command line said where); the project itself is never
        # overwritten, and without --out an existing <project>.edited file is refused (headless.run_plan).
        report = run_plan(args.project, plan, out_path=args.out, dry_run=args.dry_run, overwrite=args.out is not None)
    except (OSError, ValueError) as error:
        print(json.dumps({"ok": False, "error": f"{type(error).__name__}: {error}"}, indent=1))
        return 2
    finally:
        if log is not None:
            log.flush()
            log.stop()
    print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
