"""Causal shutter integration, shared by paused frames, playback and export."""
from copy import copy
import math


class RateView:
    def __init__(self, project, factor):
        self.project = project
        self.frame_rate = project.frame_rate*factor
        self.fps = str(self.frame_rate)
        self.motion_blur_samples = 1

    def __getattr__(self, name):
        return getattr(self.project, name)


def build(project, width, height, **options):
    import media_engine as engine
    selection = options.pop("frame_selection", None)
    window = options.pop("render_window", None)
    if isinstance(selection, engine.FrameSelection):
        window, options["duration_ms"] = selection.global_window, selection.duration_ms
    samples = project.motion_blur_samples
    factor = samples*(360//project.motion_blur_angle)
    original_clock = math.lcm(project.frame_rate.numerator, 1000)
    high = RateView(project, factor)
    effect_window = None
    if window:
        effect_window = (max(0, window[0]*factor-samples), window[1]*factor+1)
    args, graph = engine._build_graph(high, width, height, **options,
        effect_window=effect_window, render_window=None)
    graph = graph.replace("[video]", "[motionvideo]")
    first, stop = window if window else (None, None)
    trim = (f",trim=start_pts={int(first*original_clock/project.frame_rate)}:"
            f"end_pts={int(stop*original_clock/project.frame_rate)},"
            f"setpts=PTS-{int(first*original_clock/project.frame_rate)}" if window else "")
    # tmix duplicates the first available sample at the beginning; there is no
    # future lookahead, synthetic interpolation or source-motion estimation.
    graph += (f";\n[motionvideo]format=gbrap,tmix=frames={samples}:weights='"
              + " ".join("1" for _ in range(samples)) + f"':scale={1/samples},"
              f"select='not(mod(n,{factor}))',settb=1/{original_clock},"
              f"setpts=N*{int(original_clock/project.frame_rate)}{trim}[video]")
    if window and options.get("include_audio", True):
        graph = graph.replace("[audio]", "[motionaudio]")
        graph += (f";\n[motionaudio]atrim=start_sample={round(first*48000/project.frame_rate)}:"
                  f"end_sample={round(stop*48000/project.frame_rate)},asetpts=PTS-STARTPTS[audio]")
    return args, graph
