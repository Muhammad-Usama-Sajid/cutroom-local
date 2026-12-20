"""The ordinary speech chain (Talk, "Voice clarity") has the voice model RNNoise (the owner's review, 18 Nov 2026:
his three edits' voices were only 4-6 dB clearer than the source - target 15). Measured on his IMG_7232 after the
-14 LUFS loudness step: the old chain +3.4 dB, with RNNoise at 85 % +21.5 dB. Recitation is never treated like talk:
switching a clip to the Recitation (or Bayan) profile drops the Talk chain's model strength for the profile's own."""
import unittest

import audio_cleanup
from audio_cleanup import PROFILE_VALUES, filters, profile_name, with_profile


class VoiceModelChainTests(unittest.TestCase):
    def test_talk_and_voice_clarity_use_the_voice_model(self):
        self.assertEqual(PROFILE_VALUES["Talk"]["voice_denoise"], audio_cleanup.TALK_VOICE_DENOISE)
        self.assertEqual(audio_cleanup.PRESETS["Voice clarity"], PROFILE_VALUES["Talk"])
        chain = filters(PROFILE_VALUES["Talk"])
        self.assertTrue(any(item.startswith("arnndn=") and "mix=0.850" in item for item in chain), chain)
        names = [item.split("=", 1)[0] for item in chain]
        self.assertLess(names.index("arnndn"), names.index("acompressor"), "The noise goes before the compressor")
        self.assertEqual(profile_name(PROFILE_VALUES["Talk"]), "Talk")

    def test_recitation_never_keeps_the_talk_model_strength(self):
        talk = {**PROFILE_VALUES["Talk"], "noise_floor_db": -50}
        recitation = with_profile(talk, "Recitation")
        self.assertNotEqual(recitation.get("voice_denoise"), audio_cleanup.TALK_VOICE_DENOISE)
        self.assertEqual(profile_name(recitation), "Recitation")
        self.assertEqual(recitation["noise_floor_db"], -50, "The measured noise level stays")


if __name__ == "__main__":
    unittest.main()
