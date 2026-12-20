"""Hierarchical visual compositing on the global sequence clock."""
from copy import copy


def compose_groups(project, pictures, picture_clips, graph, width, height, clock,
                   duration, bypass_effects, render_window):
    import media_engine as engine
    track_order = {track.id: index for index, track in enumerate(project.tracks)}
    children = {}
    for picture in pictures:
        children.setdefault(picture_clips[picture[2]].parent_id, []).append(picture)
    groups = {clip.id: clip for clip in project.clips if clip.is_group}
    group_children = {}
    for group in groups.values():
        group_children.setdefault(group.parent_id, []).append(group)
    # Build child groups before their parents; validation already rejects cycles.
    built, counter = {}, [0]
    def overlay(base, members):
        for _order, _start, label, start, end in sorted(members):
            current = f"groupmix{counter[0]}"
            counter[0] += 1
            if label.startswith("adjust"):
                engine._adjustment_layer(graph, base, current, picture_clips[label], project, width, height,
                    f"enable='gte(t*{clock},{start*clock//1000}-0.5)*lt(t*{clock},{end*clock//1000}-0.5)'",
                    bypass_effects)
                base = current
                continue
            graph.append(f"[{base}][{label}]overlay=x=0:y=0:format=auto:eof_action=pass:repeatlast=0:shortest=0:"
                f"enable='gte(t*{clock},{start*clock//1000}-0.5)*lt(t*{clock},{end*clock//1000}-0.5)'[{current}]")
            base = current
        return base
    def build(group):
        if group.id in built:
            return built[group.id]
        members = list(children.get(group.id, []))
        for child in group_children.get(group.id, []):
            node = build(child)
            if node is not None:
                members.append(node)
        if not members or project.track(group.track_id).hidden:
            built[group.id] = None
            return None
        label = f"groupbase{counter[0]}"
        counter[0] += 1
        graph.append(f"color=c=black@0:s={width}x{height}:r={project.fps}:d={duration},format=gbrap,settb=1/{clock}[{label}]")
        label = overlay(label, members)
        proxy = copy(group)
        proxy.effect_offset_ms = group.effect_offset_ms-group.start_ms
        if not bypass_effects:
            for effect in engine.mask_steps([effect for effect in group.effects if effect.enabled]):
                if (render_window is not None and effect.kind in engine.PER_FRAME_EFFECTS and engine._animated(effect)
                        and render_window[1] - render_window[0] + 1 <= engine.PER_FRAME_LIMIT):
                    # A few frames (a paused frame): one filter per frame with that frame's keyframed values as
                    # constants, enabled on its frame only - no cubic solve per pixel (media_engine.PER_FRAME_EFFECTS).
                    # The group's clock is the sequence clock: the frame's global time goes in, the proxy's offset
                    # makes it clip-local, as the expression's T does.
                    filters = []
                    for frame_index in range(render_window[0], render_window[1] + 1):
                        items = engine._effect_filters(effect, proxy, project, width, height,
                                                       f"groupfx{counter[0]}f{frame_index}",
                                                       frame_time_ms=frame_index * 1000 / project.frame_rate)
                        gate = f"eq(floor(t*({project.fps})+0.5),{frame_index})"
                        filters += [item + f":enable='{gate}'" for item in items]
                else:
                    filters = engine._effect_filters(effect, proxy, project, width, height, f"groupfx{counter[0]}")
                    if render_window is not None and effect.kind in engine.GATED_EFFECTS:
                        first, stop = render_window
                        gate = f"gte(t*({project.fps}),{first}-0.5)*lt(t*({project.fps}),{stop+1}-0.5)"
                        filters = [item+f":enable='{gate}'" for item in filters]
                if filters:
                    after = f"groupeffect{counter[0]}"
                    counter[0] += 1
                    graph.append(f"[{label}]{','.join(filters)}[{after}]")
                    label = after
        node = (track_order[group.track_id], group.start_ms, label, group.start_ms, group.end_ms)
        built[group.id] = node
        return node
    roots = list(children.get("", []))
    for group in group_children.get("", []):
        node = build(group)
        if node is not None:
            roots.append(node)
    return overlay("base", roots)
