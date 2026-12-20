# Offline voice commands: whisper.cpp against Vosk (decision Q22)

Written 13 November 2026 for plan v2 Phase C "Natural-language quick commands, then voice" (decisions P19, Q22).
The question: which offline speech engine should turn a SHORT spoken command in Urdu, English or Hindi ("split
here", "ایک سیکنڈ سے لمبے وقفے ہٹاؤ", "यहाँ मार्कर लगाओ") into words for the quick-command rules
(quick_commands.py)? Nothing was downloaded for this: whisper.cpp is already in Cutroom (FFmpeg's whisper filter,
the installed speech models); Vosk is NOT on this PC (neither the `vosk` package nor a model), so its side is
taken from its documentation (alphacephei.com/vosk, the vosk-api repository, PyPI), read on 13 November 2026,
and is marked "from documentation" below. The table rows are longer than 120 characters because a table cannot
wrap.

## The two engines

| | whisper.cpp (FFmpeg `whisper` filter) | Vosk (Kaldi) |
| --- | --- | --- |
| On this PC | Yes: FFmpeg 9.0.2 (gyan full build) has the filter; models base, small, medium installed; test model base | No: `pip install vosk` (14 MB wheel, Apache 2.0, last release 0.3.45 of December 2022) plus a model per language - from documentation |
| Licence | MIT (whisper.cpp and the model weights) | Apache 2.0 (toolkit); models Apache 2.0, a few AGPL / LGPL |
| Works offline | Yes, entirely | Yes, entirely ("works offline, even on lightweight devices") |
| Languages for us | One multilingual model hears Urdu, Hindi, English and Arabic and detects the language itself | One model per language: English (40 MB small, 1.8 GB large), Indian English (36 MB small), Hindi (42 MB small, 1.5 GB large). **No Urdu model in the official list** (13 November 2026) |
| Model sizes | tiny 75 MB, base 142 MB, small 466 MB, large-v3-turbo-q5_0 547 MB | about 50 MB per language (small); 1-2 GB (large) |
| Accuracy on commands | Multilingual; Urdu is usable from `base`, better from `small` (research R2: Urdu word errors 41-56 % for small, 18-26 % for the large models on long speech) | Hindi small: 21-25 % word error on the listed test sets; English small about 10 %; nothing for Urdu |
| How it listens | Whole chunks: whisper pads every chunk to 30 s inside the model, so a 1 s command costs the same as 30 s of speech | Streaming: words appear while you speak ("zero-latency response with streaming API"); a final result at the end |
| Timestamps / confidence | Segment times; no word confidence in the filter's JSON | Word times and confidence per word |
| Latency measured on this PC (below) | 4-12 s per command through the FFmpeg filter (a new process loads the model each time) | Not measured (not installed); the documentation claims streaming with no wait |

## Latency measured on this PC (13 November 2026)

Method: six short English commands made by FFmpeg's `flite` voice as 16 kHz PCM, sent to the whisper filter
through a pipe (`voice_commands.transcribe_pcm`, no sound on disk), test model `ggml-base.bin`, CPU only, while
two other helpers were working on the same 8 GB laptop (so the numbers are a slow day, not a best case).
The repeat of "split here" at the end of the run took 4.0 s with the model file warm in the file cache.

| Command (1-2.4 s of sound) | Wall time, base model | Heard | Quick command |
| --- | --- | --- | --- |
| "split here" | 7.3 s (11.3 s with language auto; 4.0 s on a repeat with the file cache warm) | Split here | split |
| "undo" | 11.5 s | And you. | not understood - the synthetic voice, not whisper |
| "remove pauses longer than one second" | 7.1 s | Remove Puss is longer than one second. | not understood (one wrong word) |
| "add a marker here called intro" | 8.8 s | Add a marker here called intro. | marker "intro" |
| "mute the clip" | 5.9 s | New the clip. | not understood (synthetic voice) |
| "go to one thirty" | 6.4 s | Go to 130. | go to 1:30 (the rules now take "130") |

What the numbers say:

1. Through the FFmpeg filter, every command pays for a fresh FFmpeg process that loads the 142 MB model from disk
   and for whisper's 30 s padding. That is 4-12 s for a one-second command on this laptop - correct, offline and
   private, but not instant. `language=en` was no faster than `auto`, so auto detection stays (Urdu, English and
   Hindi in one button).
2. The words that come back are good enough for the rules on real speech ("split here", "add a marker here called
   intro" were exact). The misses above are the flite voice's flat consonants ("mute" -> "new", "undo" -> "and
   you"); they are not a measure of a real microphone.
3. Keeping the model loaded is the whole difference. whisper.cpp's own server or library keeps the model in memory
   and answers a short command in about 1-2 s on a CPU like this one (its published "base" timings; to be measured
   here when it is built in); Vosk's streaming answers while you speak. Neither is in Cutroom today.

## The decision taken (what is built now)

- The push-to-talk path uses **whisper.cpp through FFmpeg's whisper filter**: it is already installed, pinned and
  checked (transcription.MODEL_FILES), one multilingual model covers Urdu, Hindi and English, and it needs no new
  package. The owner's installed model is used (the fastest one that hears Urdu first: base, then small; or
  CUTROOM_WHISPER_MODEL); the Draft download in Transcribe Media Offline is enough.
- The sound never touches the disk: QAudioSource records into memory only while the button is held, FFmpeg reads
  the PCM from a pipe, and only the words come back (a small JSON file deleted at once). No always-on listening.
- Latency is 4-12 s per command on this PC today. The button shows "Working out the words..." meanwhile, so the
  owner knows it is thinking, and the words are shown before the command runs.

## What would make it fast (next, not now)

1. A resident whisper.cpp: the `whisper-server` of whisper.cpp (MIT) kept running on 127.0.0.1 with the model
   loaded, or the `pywhispercpp` binding in-process. Expected 1-2 s per command with base on this CPU. The pipe
   path stays as the fallback.
2. Vosk for English and Hindi only: 40-42 MB models, streaming, word confidence - but no Urdu model, which is the
   owner's first language of command; so Vosk would be an addition for Hindi / English, never the only engine.
3. A grammar: both engines can be limited to the command vocabulary (Vosk takes a word list; whisper.cpp takes a
   prompt), which cuts the misses like "Puss is" for "pauses".

## Microphone and recording

- QtMultimedia's `QAudioSource` (already in Cutroom's build: QT_USED has QtMultimedia for playback) records the
  default input device; `sounddevice` is not installed and is not needed. The default device on this PC is the
  laptop's microphone array, 16 kHz mono 16-bit supported directly.
- A recording is at most 12 s (MAX_SECONDS) and at least 0.4 s (a shorter hold is a slip of the hand).
- The first time the button is held, a plain note says that the microphone is used only while the button is held,
  that the words are made on this PC and that nothing is kept; the note is shown once (a flag file in the data
  folder) and the owner holds the button again to speak.
