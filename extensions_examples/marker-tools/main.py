"""Example Cutroom Local extension (API version 1).

Install it with Extensions > Manage Extensions > Install from Folder and pick
this folder (or zip it first). It shows the whole supported API surface.
"""


def activate(api):
    def add_markers():
        project = api.project_snapshot()
        duration = project.duration_ms
        if duration <= 0:
            api.show_status("Add clips first.")
            return
        cues = [(start, min(start + 5000, duration), f"Beat {index + 1}")
                for index, start in enumerate(range(0, duration, 5000))]
        # Everything inside edit() is ONE undoable step, however many calls.
        api.edit(lambda editor: editor.add_markers_from_cues(cues))
        api.show_status(f"Added {len(cues)} markers.")

    def summary():
        project = api.project_snapshot()
        api.show_status(f"{len(project.clips)} clips, {len(project.markers)} markers, "
                        f"{project.duration_ms / 1000:.1f} s.")

    api.add_command("Add Markers Every 5 Seconds", add_markers)
    api.add_command("Show Timeline Summary", summary)
