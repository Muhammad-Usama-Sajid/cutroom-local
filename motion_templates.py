"""Portable editable templates, instantiated as ordinary clips and effects; and the motion commands of plan
version 2 B6 (section 6.5 rows 3-4, 6): named motion presets on keyframes, springs, staggers and Draw On, attached
to the Editor by attach() (command_catalog.install_commands) like text_behind's command."""
from copy import deepcopy
from dataclasses import asdict

from effects import Graphic, Keyframe, effect_from_dict, graphic_from_dict, new_effect
from composition_data import checked_project, create_composition
from easing import MOTION_PRESETS, preset_curve, preset_duration, validate_curve
import fonts


def validate(kind, payload):
    if kind == "motion_title":
        if set(payload) != {"project"}:
            raise ValueError("A motion title contains its editable project.")
        child = checked_project(payload["project"])
        if not child.clips:
            raise ValueError("A motion title needs editable layers.")
    elif kind == "transition":
        if set(payload) != {"style", "duration_ms", "curve", "audio"}:
            raise ValueError("Invalid transition template.")
        if payload["style"] not in ("dissolve", "fade_in", "fade_out"):
            raise ValueError("Unsupported transition style.")
        if type(payload["duration_ms"]) is not int or not 1 <= payload["duration_ms"] <= 60000:
            raise ValueError("Transition duration must be 1 to 60000 milliseconds.")
        if type(payload["audio"]) is not bool:
            raise ValueError("Transition audio must be on or off.")
        validate_curve(payload["curve"])
    elif kind == "caption":
        if set(payload) != {"graphic", "effects"} or graphic_from_dict(payload["graphic"]).kind != "text":
            raise ValueError("A caption template needs editable text and effects.")
        if not isinstance(payload["effects"], list) or len(payload["effects"]) > 100:
            raise ValueError("Invalid caption effect stack.")
        for item in payload["effects"]:
            effect_from_dict(item)
    else:
        raise ValueError("Unknown motion template kind.")


def title_from_clip(project, clip_id):
    snapshot = deepcopy(project)
    cid = create_composition(snapshot, "Motion Title", [clip_id])
    return {"project": snapshot.source(snapshot.clip(cid).source_id).graphic.composition}


def insert_title(project, payload, start_ms):
    from project import Clip, Source, Track, new_id
    validate("motion_title", payload)
    child = checked_project(payload["project"])
    child.id = new_id()  # Independent editable instance, never a live library link.
    source = Source(new_id(), "", child.name, "Graphic", child.duration_ms, True, True,
        child.width, child.height, float(child.frame_rate), graphic=Graphic(kind="composition", text="", composition=child.to_dict()))
    track = Track(new_id(), child.name, "Video")
    clip = Clip(new_id(), source.id, track.id, start_ms, 0, child.duration_ms)
    project.sources.append(source)
    project.tracks.append(track)
    project.clips.append(clip)
    return clip.id


def apply_transition(project, clip_id, payload):
    from project import Editor, new_id
    validate("transition", payload)
    clip = project.clip(clip_id)
    Editor._unlocked(project, clip.track_id, clip)
    if clip.is_group or project.track(clip.track_id).kind != "Video":
        raise ValueError("Select a picture clip for the transition.")
    duration = min(payload["duration_ms"], clip.duration_ms)
    style = payload["style"]
    if style == "dissolve":
        order = {t.id: index for index, t in enumerate(project.tracks)}
        candidates = [c for c in project.clips if c.id != clip.id and not c.is_group
            and c.parent_id == clip.parent_id and project.track(c.track_id).kind == "Video"
            and not project.track(c.track_id).hidden and order[c.track_id] < order[clip.track_id]
            and c.start_ms <= clip.start_ms < c.end_ms <= clip.end_ms]
        if not candidates:
            raise ValueError("A dissolve needs an outgoing picture overlapping beneath the selected incoming clip. Move them onto separate video tracks first.")
        outgoing = max(candidates, key=lambda c: (order[c.track_id], c.start_ms))
        Editor._unlocked(project, outgoing.track_id, outgoing)
        overlap = outgoing.end_ms-clip.start_ms
        if overlap != duration:
            raise ValueError(f"The selected overlap is {overlap} ms. Set the template duration or adjust the overlap to match exactly.")
        if payload["audio"]:
            outgoing.audio_fade_out_ms = duration
    transform = new_effect("transform")
    start = clip.effect_offset_ms + (clip.duration_ms-duration if style == "fade_out" else 0)
    first, last = (1.0, 0.0) if style == "fade_out" else (0.0, 1.0)
    transform.keyframes["opacity"] = [Keyframe(start, first, "cubic", deepcopy(payload["curve"])),
                                       Keyframe(start+duration, last)]
    clip.effects.append(transform)
    if payload["audio"]:
        if style == "fade_out":
            clip.audio_fade_out_ms = duration
        else:
            clip.audio_fade_in_ms = duration


def preset_transition(preset: str, duration_ms=None, audio: bool = False) -> dict:
    """A transition template payload (apply_transition) that uses a motion preset's easing (plan v2 B6 row 4):
    "Enter" and "Back-out" fade the clip in with their curve, "Exit" fades it out, "Move" is a dissolve. The
    length is the preset's own unless ``duration_ms`` is given."""
    if preset not in MOTION_PRESETS:
        raise ValueError(f"Choose a motion preset: {', '.join(MOTION_PRESETS)}.")
    style = {"Enter": "fade_in", "Back-out": "fade_in", "Exit": "fade_out", "Move": "dissolve"}[preset]
    return {"style": style, "duration_ms": preset_duration(preset, duration_ms), "curve": preset_curve(preset),
            "audio": bool(audio)}


def caption_from_clip(project, clip_id):
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if source.graphic is None or source.graphic.kind != "text":
        raise ValueError("Select an editable text clip to save its caption style.")
    effects = deepcopy(clip.effects)
    for effect in effects:
        for keys in effect.keyframes.values():
            for key in keys:
                key.time_ms -= clip.effect_offset_ms
    return {"graphic": asdict(source.graphic), "effects": [asdict(e) for e in effects]}


def insert_captions(project, payload, cues):
    from project import Clip, Source, Track, new_id
    from subtitles import MAX_CUES
    validate("caption", payload)
    if not cues or len(cues) > MAX_CUES:
        raise ValueError("Choose a sidecar containing 1 to 5000 caption cues.")
    track = Track(new_id(), "Captions", "Video")
    project.tracks.append(track)
    created = []
    for cue in cues:
        start, end, text = cue[:3]
        words = list(cue[3]) if len(cue) > 3 and cue[3] else []
        if type(start) is not int or type(end) is not int or not 0 <= start < end or not isinstance(text, str) or not text.strip():
            raise ValueError("Caption cues need text and nonempty increasing time ranges.")
        graphic = graphic_from_dict(deepcopy(payload["graphic"]))
        graphic.text = text
        if len(cue) > 4 and cue[4] is not None:  # This line's own place: {"y": canvas pixels} (off a face).
            place = cue[4]
            if not isinstance(place, dict) or set(place) - {"y"} or isinstance(place.get("y"), bool)                     or not isinstance(place.get("y"), (int, float)):
                raise ValueError("A caption cue's fifth item is its place: {\"y\": pixels from the top}.")
            graphic.y = float(min(max(0.0, float(place["y"])), max(0.0, project.height - graphic.height)))
        # Urdu words in the stock font get Noto Nastaliq Urdu (decision 43); a chosen font is kept.
        graphic.font_family = fonts.default_family(graphic.font_family, text)
        if words and len(words) == len(text.split()):
            # Per-word timings (timeline ms) become graphic-time windows for the spoken-word highlight.
            times, previous = [], 0
            for word_start, word_end, _word in words:
                first = max(previous, min(end - start, int(word_start) - start))
                last = max(first, min(end - start, int(word_end) - start))
                times.append([first, last])
                previous = first
            graphic.word_times = times
        source = Source(new_id(), "", text[:80], "Graphic", end-start, True, False,
                        project.width, project.height, graphic=graphic)
        clip = Clip(new_id(), source.id, track.id, start, 0, end-start)
        clip.effects = [effect_from_dict(deepcopy(item)) for item in payload["effects"]]
        for effect in clip.effects:
            effect.id = new_id()
            if effect.kind == "fade":
                effect.params["end_ms"] = end-start
        project.sources.append(source)
        project.clips.append(clip)
        created.append(clip.id)
    return created


def default_caption(project):
    """The default caption style: the lower part of the picture, and in a vertical video above the bottom fifth
    where Shorts, Reels and TikTok put their buttons (the safe-zone rule; the old 0.74 placement reached into it)."""
    vertical = project.height > project.width
    top = .58 if vertical else .74
    return {"graphic": asdict(Graphic(text="Caption", x=project.width*.08, y=project.height*top,
        width=project.width*.84, height=project.height*.2, font_size=project.height*.055,
        alignment="center", stroke_width=max(1, project.height*.002), stroke_color="#000000")), "effects": []}


def starter_title(project, style):
    from project import Editor, Project
    child = Project.new(style)
    child.width, child.height, child.fps = project.width, project.height, project.fps
    editor = Editor(child)
    w, h = project.width, project.height
    if style == "Lower Third":
        background = Graphic(kind="rectangle", text="", x=w*.05, y=h*.7, width=w*.6, height=h*.22, color="#2358a8")
        title = Graphic(text="Your title", x=w*.075, y=h*.72, width=w*.55, height=h*.17, font_size=h*.055)
    elif style == "Quote Card":
        background = Graphic(kind="rectangle", text="", x=w*.1, y=h*.2, width=w*.8, height=h*.6, color="#17253b")
        title = Graphic(text="Your quote", x=w*.15, y=h*.25, width=w*.7, height=h*.5, font_size=h*.07, alignment="center")
    elif style == "Vertical Caption":
        background = Graphic(kind="rectangle", text="", x=w*.05, y=h*.7, width=w*.9, height=h*.24, color="#17253b")
        title = graphic_from_dict(default_caption(project)["graphic"])
    else:
        raise ValueError("Choose a starter title style.")
    ids = [editor.add_graphic(background, "v1", duration_ms=3000, name="Card"),
           editor.add_graphic(title, "v2", duration_ms=3000, name="Editable text")]
    group = editor.create_layer_group("Title animation", ids)
    effect = editor.project.clip(group).effects[0]
    editor.set_keyframe(group, effect.id, "opacity", 0, 0, "cubic", curve=[.42, 0, .58, 1])
    editor.set_keyframe(group, effect.id, "opacity", 250, 1)
    editor.set_keyframe(group, effect.id, "opacity", 2750, 1)
    editor.set_keyframe(group, effect.id, "opacity", 3000, 0)
    return {"project": editor.project.to_dict()}


# ----------------------------------------------------------------------------- the motion commands (plan v2 B6)
def _merge_keys(effect, parameter: str, keys: list) -> None:
    """``keys`` replace the parameter's keys inside their span; keys outside it stay."""
    first, last = keys[0].time_ms, keys[-1].time_ms
    kept = [key for key in effect.keyframes.get(parameter, []) if not first <= key.time_ms <= last]
    effect.keyframes[parameter] = sorted(kept + keys, key=lambda key: key.time_ms)


def _number(value, label: str) -> float:
    import math
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f"{label} must be a number.")
    return float(value)


def apply_motion_preset(self, clip_id: str, effect_id: str, parameter: str, preset: str, from_value: float,
                        to_value: float, start_ms: int, duration_ms: int | None = None) -> None:
    """keyframe.motion_preset: two keyframes move ``parameter`` from ``from_value`` to ``to_value`` with a named
    motion preset's easing (easing.MOTION_PRESETS: Enter, Exit, Move, Back-out; the overshoot and plain presets
    too), from ``start_ms`` on the effect clock for the preset's own length or ``duration_ms``. Keys inside that
    span are replaced, the others stay. One undo."""
    from effects import EFFECT_SPECS, keyframes_from_preset

    def change(project):
        _clip, effect = self._effect(project, clip_id, effect_id)
        if parameter not in EFFECT_SPECS[effect.kind]["animatable"]:
            raise ValueError("This parameter does not support animation.")
        if type(start_ms) is not int:
            raise ValueError("The motion's start is a whole number of milliseconds on the effect clock.")
        keys = keyframes_from_preset(preset, _number(from_value, "The start value"), _number(to_value, "The end value"),
                                     start_ms, duration_ms)
        _merge_keys(effect, parameter, keys)
    self._change(change)


def apply_spring(self, clip_id: str, effect_id: str, parameter: str, from_value: float, to_value: float,
                 start_ms: int, stiffness: float = 170.0, damping: float = 26.0, mass: float = 1.0,
                 velocity: float = 0.0, duration_ms: int | None = None) -> int:
    """keyframe.spring: ``parameter`` springs from ``from_value`` to ``to_value`` like a damped spring
    (easing.spring_keys: stiffness pulls to the target, damping takes the bounce away, mass slows it), one linear
    key per sequence frame from ``start_ms`` on the effect clock until it has settled (or ``duration_ms``).
    Values are kept inside the parameter's range. Returns the number of keys. One undo."""
    from effects import EFFECT_SPECS
    from easing import spring_keys

    def change(project):
        _clip, effect = self._effect(project, clip_id, effect_id)
        spec = EFFECT_SPECS[effect.kind]
        if parameter not in spec["animatable"]:
            raise ValueError("This parameter does not support animation.")
        if type(start_ms) is not int:
            raise ValueError("The spring's start is a whole number of milliseconds on the effect clock.")
        low, high = spec["ranges"][parameter]
        keys = spring_keys(_number(from_value, "The start value"), _number(to_value, "The end value"),
                           start_ms=start_ms, fps=project.fps, stiffness=stiffness, damping=damping, mass=mass,
                           velocity=velocity, duration_ms=duration_ms)
        _merge_keys(effect, parameter, [Keyframe(time_ms, max(low, min(high, value))) for time_ms, value in keys])
        return len(keys)
    return self._change(change)


def stagger_animation(self, clip_ids: list, step_ms: int, order: str = "forward", seed: int = 1) -> list:
    """keyframe.stagger: the layers' animations start one after another - every keyframe of every effect of the
    clip number n moves later by its stagger offset (easing.stagger_offsets: ``step_ms`` apart in ``order``:
    forward, reverse, centre, edges or random). Returns the offsets in the clips' order. One undo."""
    from easing import stagger_offsets

    def change(project):
        if not isinstance(clip_ids, list) or not clip_ids or len(set(clip_ids)) != len(clip_ids):
            raise ValueError("Stagger a list of different clips.")
        offsets = stagger_offsets(len(clip_ids), step_ms, order=order, seed=seed)
        for clip_id, offset in zip(clip_ids, offsets):
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            for effect in clip.effects:
                for keys in effect.keyframes.values():
                    for key in keys:
                        key.time_ms += offset
        return offsets
    return self._change(change)


def add_draw_on(self, clip_id: str, duration_ms: int, direction: str = "left_to_right", preset: str = "Move",
                start_ms: int | None = None, softness: float = 4.0) -> str:
    """effect.draw_on: a Draw On effect that reveals the clip over ``duration_ms`` from ``start_ms`` on the
    effect clock (the clip's start when omitted) in ``direction``, its progress keyed 0 -> 1 with a motion
    preset's easing. The reveal's box is the graphic's own box (a title, shape or path: the front crosses just
    it), the whole frame for any other clip. It goes first in the effect list, so a Transform moves the
    half-drawn picture as one. Returns the effect id. One undo."""
    from effects import EFFECT_SPECS, keyframes_from_preset

    def change(project):
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        if project.track(clip.track_id).kind != "Video":
            raise ValueError("Draw On works on a picture clip (a video track).")
        if clip.is_group:
            raise ValueError("Draw On works on one layer, not a group (draw each layer on).")
        if direction not in EFFECT_SPECS["draw_on"]["choices"]["direction"]:
            raise ValueError("Choose a reveal direction: " + ", ".join(EFFECT_SPECS["draw_on"]["choices"]["direction"]) + ".")
        if type(duration_ms) is not int or not 1 <= duration_ms <= 600_000:
            raise ValueError("The reveal takes a whole number of milliseconds from 1 to 600000.")
        start = clip.effect_offset_ms if start_ms is None else start_ms
        if type(start) is not int:
            raise ValueError("The reveal's start is a whole number of milliseconds on the effect clock.")
        effect = new_effect("draw_on")
        effect.params["direction"] = direction
        effect.params["softness"] = _number(softness, "The front's softness")
        source = project.source(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if source.media_type == "Graphic" and graphic is not None and graphic.kind != "composition":
            width, height = max(1.0, float(project.width)), max(1.0, float(project.height))
            effect.params["x"] = round(max(-1.0, min(1.0, float(graphic.x) / width)), 4)
            effect.params["y"] = round(max(-1.0, min(1.0, float(graphic.y) / height)), 4)
            effect.params["w"] = round(max(0.001, min(2.0, float(graphic.width) / width)), 4)
            effect.params["h"] = round(max(0.001, min(2.0, float(graphic.height) / height)), 4)
        effect.keyframes["progress"] = keyframes_from_preset(preset, 0.0, 1.0, start, duration_ms)
        position = 1 if clip.effects and clip.effects[0].kind == "subject" else 0
        clip.effects.insert(position, effect)
        return effect.id
    return self._change(change)


# ----------------------------------------------------------------------------- personalities and cue on word (row 12)
def _personality_times(keys, first: int, last: int, tempo: float, shift: int) -> list[int]:
    """New key times: keys in the clip's first half (its entrance) are spread by ``tempo`` from their first key and
    moved later by ``shift``; keys in the second half (its exit) are spread by ``tempo`` back from their last key;
    all stay inside the clip and in order, at least 1 ms apart."""
    middle = (first + last) / 2
    head, tail = keys[0].time_ms, keys[-1].time_ms
    times = []
    for key in keys:
        if key.time_ms <= middle:
            value = min(middle, head + (key.time_ms - head) * tempo + shift)
        else:
            value = max(middle, tail - (tail - key.time_ms) * tempo)
        times.append(int(round(max(first, min(last, value)))))
    for index in range(1, len(times)):
        times[index] = max(times[index], times[index - 1] + 1)
    return times


def apply_motion_personality(self, clip_ids: list, personality: str, add_missing: bool = True) -> dict:
    """keyframe.motion_personality: one way of moving (easing.MOTION_PERSONALITIES: Calm, Energetic, Documentary,
    Playful, Premium, Corporate) on the clips' keyframes: every move in a clip's first half gets the personality's
    entrance curve, every move in its second half its exit curve; the entrance keys are spread by its tempo from
    their first key, the exit keys back from their last key, and with several clips each next clip's entrance
    starts the personality's stagger later. A clip with no animation gets a fade in (and a fade out when it is long
    enough) on its Transform, unless ``add_missing`` is false. One undo. Returns {"personality", "clips", "keys"}."""
    from easing import PERSONALITY_ENTER_MS, PERSONALITY_EXIT_MS, personality as find_personality
    style = find_personality(personality)
    enter_curve, exit_curve = list(style["enter"]), list(style["exit"])
    validate_curve(enter_curve)
    validate_curve(exit_curve)

    def change(project):
        if not isinstance(clip_ids, list) or not clip_ids or len(set(clip_ids)) != len(clip_ids):
            raise ValueError("Give a list of different clips.")
        tempo, step = float(style["tempo"]), int(style["stagger_ms"]) if len(clip_ids) > 1 else 0
        count = 0
        for number, clip_id in enumerate(clip_ids):
            clip = project.clip(clip_id)
            self._unlocked(project, clip.track_id, clip)
            if project.track(clip.track_id).kind != "Video":
                raise ValueError("A motion personality moves picture layers (a title, a graphic, a video clip).")
            first, last = clip.effect_offset_ms, clip.effect_offset_ms + clip.duration_ms
            animated = [keys for effect in clip.effects for keys in effect.keyframes.values() if len(keys) >= 2]
            pace = tempo
            if not animated and add_missing:
                pace = 1.0  # The new fade already has the personality's lengths.
                effect = next((item for item in clip.effects if item.kind == "transform"), None)
                if effect is None:
                    effect = new_effect("transform")
                    clip.effects.append(effect)
                enter = max(1, round(PERSONALITY_ENTER_MS * tempo))
                leave = max(1, round(PERSONALITY_EXIT_MS * tempo))
                keys = [Keyframe(first, 0.0), Keyframe(first + min(enter, clip.duration_ms // 2), 1.0)]
                if clip.duration_ms >= enter + leave + 500:
                    keys += [Keyframe(last - leave, 1.0), Keyframe(last, 0.0)]
                effect.keyframes["opacity"] = keys
                animated = [keys]
            for keys in animated:
                keys.sort(key=lambda key: key.time_ms)
                times = _personality_times(keys, first, last, pace, number * step)
                for key, time_ms in zip(keys, times):
                    key.time_ms = time_ms
                for key, following in zip(keys, keys[1:]):
                    if key.interpolation == "hold":
                        continue
                    key.interpolation = "cubic"
                    key.curve = list(enter_curve if (key.time_ms + following.time_ms) / 2 <= (first + last) / 2
                                     else exit_curve)
                count += len(keys)
        return {"personality": style["name"], "clips": len(clip_ids), "keys": count}
    return self._change(change)


def _spoken(word: str) -> str:
    import re
    return re.sub(r"[^\w]+", "", str(word).casefold())


def spoken_words(project) -> list[tuple[int, int, str]]:
    """Every word heard on the timeline with its time there: the transcript words (whisper's or the forced
    aligner's) of each enabled clip, mapped through its In and speed; a video and its linked sound give one copy."""
    from pause_cleanup import transcript_word_lines
    seen, words = set(), []
    for clip in project.clips:
        if clip.is_group or not getattr(clip, "enabled", True):
            continue
        for start, end, text in transcript_word_lines(project, clip.id):
            key = (start, _spoken(text))
            if key not in seen:
                seen.add(key)
                words.append((start, end, text))
    return sorted(words)


def word_times(project, words: str, after_ms: int = 0) -> list[tuple[int, int]]:
    """(start, end) on the timeline of every time ``words`` (one word or a few in a row) are spoken at or after
    ``after_ms``; case and punctuation do not matter."""
    wanted = [_spoken(part) for part in str(words).split() if _spoken(part)]
    if not wanted:
        raise ValueError("Give the word to cue on.")
    heard = [(start, end, _spoken(text)) for start, end, text in spoken_words(project)]
    found = []
    for index in range(len(heard) - len(wanted) + 1):
        if [item[2] for item in heard[index:index + len(wanted)]] == wanted and heard[index][0] >= after_ms:
            found.append((heard[index][0], heard[index + len(wanted) - 1][1]))
    return found


def cue_on_word(self, clip_id: str, word: str, occurrence: int = 1, offset_ms: int = 0, after_ms: int = 0) -> int:
    """clip.cue_on_word: a title's or callout's In moves to the moment ``word`` is spoken (the transcript's word
    times: whisper's, or the forced aligner's after Re-time Words) - its ``occurrence``-th time at or after
    ``after_ms``, plus ``offset_ms`` (negative: a little before). The clip keeps its length and track. One undo.
    Returns the new start (timeline ms)."""
    for value, label in ((occurrence, "occurrence"), (offset_ms, "offset_ms"), (after_ms, "after_ms")):
        if type(value) is not int:
            raise ValueError(f"{label} is a whole number.")
    if occurrence < 1:
        raise ValueError("occurrence counts from 1 (the first time the word is spoken).")
    clip = self.project.clip(clip_id)
    if clip.is_group:
        raise ValueError("Cue one title or callout clip, not a group.")
    found = word_times(self.project, word, after_ms)
    if len(found) < occurrence:
        said = f"{len(found)} time(s)" if found else "not at all"
        raise ValueError(f"'{word}' is spoken {said} in the transcript words on the timeline"
                         + (f" after {after_ms} ms" if after_ms else "") + "; transcribe the talk or check the word.")
    start = found[occurrence - 1][0] + offset_ms
    if start < 0:
        raise ValueError("The offset puts the clip before the start of the timeline.")
    self.move_clip(clip_id, int(start))
    return int(start)


METHODS = {"apply_motion_preset": apply_motion_preset, "apply_spring": apply_spring,
           "stagger_animation": stagger_animation, "add_draw_on": add_draw_on,
           "apply_motion_personality": apply_motion_personality, "cue_on_word": cue_on_word}


def attach(editor_class) -> None:
    """Give the Editor the motion commands (keyframe.motion_preset, keyframe.spring, keyframe.stagger,
    effect.draw_on)."""
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)
