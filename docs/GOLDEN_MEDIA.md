# Golden test media

Status: collected on 12 November 2026. 47 media files (1313 MB, 1.28 GB) and 6 caption files are in
`test_media/golden/`. Git ignores that folder (`/test_media/` in `.gitignore`), so none of the media is committed.
This file and `tests/golden_media.json` are the record: where each file came from, who made it, its licence, what
must be credited, and its SHA-256.

The owner asked for this on 12 November 2026 (decisions S01, Q13 and X12 in `docs/DECISIONS.md`): legally reusable
footage for 5-10 repeatable golden test projects, each file's source and licence recorded, restricted media kept
out of the public repository. This work only collected and documented. It built no projects and changed no app
code. The golden projects were built later the same day from these files: section 11.

**Research only, not legal advice.** Every licence statement below is quoted or paraphrased from the source named
next to it, as read on 12 November 2026. Sites change their terms. Before any of these files is shown outside this
PC, read the source page again.

---

## 1. What the owner should know first

- **Nothing in `test_media/golden/` may go into the public repository, an installer or an asset pack.** Ten clips
  come from Mixkit and Coverr, whose licences forbid passing on the raw files. Keeping the whole folder private is
  the simple rule.
- **Bayan: nothing was downloaded.** No Urdu Islamic lecture was found with a licence that clearly comes from the
  speaker or the publisher. Section 7 says what was found and why it was left. The golden Bayan project waits for
  the owner's own recordings. Until then the one-hour NASA lecture (T3) can stand in for the length and the shape
  of a Bayan, not for its language or content.
- **Quran recitation: five files, all by one reciter who published them himself** (Aaqib Azeez, on Wikimedia
  Commons, under CC0 and CC BY-SA 4.0). It is a volunteer's recitation, not a famous qari's. Recordings of famous
  reciters were seen on Commons and on archive.org and left alone: an uploader's licence tag on such a recording
  proves nothing without the rights holder's own release.
- **Nasheed without instruments: nothing found** with a CC0 or CC BY licence from the rights holder. The `music/`
  folder holds three ordinary instrumental pieces. They are generic music and are NOT for Islamic videos.
- **A true HDR clip (PQ or HLG) is still missing.** The two high-bit-depth files (D2, D6) are not tagged HDR.
  Section 7 lists licensed HDR clips that were too large for the 1.5 GB limit.
- **Credit becomes a licence condition once anything is shown in public.** Section 5 has the exact lines. As
  private test inputs the files need none.
- **Three files may never be shared in an edited form** (no-derivatives licences): U3, U4 and D6. They are fine
  as private test inputs.
- **Seven files are share-alike** (CC BY-SA): Q2, Q3, Q4, Q6, Q7, S2 and B9. A published work that includes one of
  them must carry the same licence.
- **People can be recognised** in the NASA interviews, and may be in a few b-roll clips (nobody watched them).
  NASA's guidelines say commercial use of such media may need the person's permission.
- **Coverr forbids using its content to train, fine-tune or evaluate AI models.** Use B7 and B8 as plain b-roll in
  render tests; keep them out of the model evaluation set.
- **Three things about how the collecting went** are worth a look in section 6: `commons.wikimedia.org` does not
  resolve on this PC; `download.blender.org` and `librivox.org` name Anthropic's training crawlers in their
  robots.txt; and Wikimedia answered "too many requests" once, after which requests to it were spaced 75 seconds
  apart.

## 2. What was collected

| Folder in `test_media/golden/` | Files | Size | Licences |
|---|---|---|---|
| `talking_head/` Talking head, interview and lecture (English) | 3 | 261.8 MB | NASA media (not copyrighted in the US) |
| `conversation/` Podcast and two-person conversation | 2 | 43.6 MB | NASA media (not copyrighted in the US) |
| `urdu_hindi/` Urdu and Hindi speech | 6 | 27.5 MB | Public domain; CC BY-ND 3.0 |
| `quran_islamic/` Quran recitation and Islamic audio | 10 | 164.5 MB | CC0 1.0; CC BY-SA 4.0; Public domain |
| `broll/` B-roll | 9 | 237.5 MB | Mixkit Free License; Coverr licence; CC BY-SA 2.5 |
| `vertical/` Vertical 9:16 | 4 | 159.2 MB | NASA media (not copyrighted in the US); Mixkit Free License |
| `screen_recording/` Screen recording and tutorial | 2 | 21.5 MB | CC BY 3.0; CC BY-SA 3.0 |
| `music/` Music beds (generic music, NOT for Islamic videos) | 3 | 20.2 MB | Public domain; CC BY 3.0 |
| `difficult/` Difficult cases | 6 | 334.0 MB | NASA media (not copyrighted in the US); CC BY 4.0; CC0 1.0; Public domain; CC BY-NC-ND 4.0 |
| `open_movies/` Open movies (Blender trailers; extra, not on the wanted list) | 2 | 43.4 MB | CC BY 3.0 |
| **Total** | **47** | **1313.2 MB** | |

The aim was 25-40 files and at most about 1.5 GB. The count is a little over the aim because many of the files are
small audio recordings (the 19 audio-only files weigh 109 MB together).

Rules for whoever builds the golden projects:

1. Treat Q1-Q5 as Quran recitation under the owner's rules (R15, X3, 27): no music or nasheed under them, no
   automatic cuts inside them, verse captions only from a verified text.
2. Q6 and Q7 are the adhan, Q8 and Q9 are an English translation read aloud, Q10 is an Arabic book reading. None
   of them is recitation and none is a Bayan. Do not use the adhan as a background bed.
3. `music/` is ordinary instrumental music for ducking tests in non-Islamic projects only.
4. Keep the Mixkit, Coverr, CC BY-ND and CC BY-NC-ND files out of anything that leaves this PC, including test
   reports with frames or sound in them.
5. A file's SHA-256 in `tests/golden_media.json` is the identity of the test input. If a file is fetched again
   and the hash differs, the golden baseline made from the old file no longer applies.

## 3. The files

Lengths, frame sizes and frame rates are what ffprobe 9.0.2 reported for the downloaded file. Sizes are in MB of 1
048 576 bytes. "Sound" says whether the file has an audio stream. Every file was downloaded on 12 November 2026.
The same facts, with codec details, are in `tests/golden_media.json` under the same ids.

### 1. Talking head, interview and lecture (English)

All three are NASA videos and each comes with the caption file NASA published for it, which gives the golden
projects a reference transcript. T2's captions keep the speaker's "uh"s, which suits filler-word removal. T3 is a
complete one-hour lecture and is also a variable-frame-rate file.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| T1 | `nasa_60_seconds_janet_lane_1080p.mp4` | 1:00 | 1920x1080, 30 fps, h264 | aac, 2 ch | en | NASA media (not copyrighted in the US) | 35.9 MB |
| T2 | `nasa_behnken_demo2_mission_720p.mp4` | 5:02 | 1280x720, 30 fps, h264 | aac, 2 ch | en | NASA media (not copyrighted in the US) | 82.8 MB |
| T3 | `nasa_goddard_colloquium_lecture_macdonald_720p_vfr.mp4` | 1:01:48 | 1280x720, 30.014 fps (variable), h264 | aac, 1 ch | en | NASA media (not copyrighted in the US) | 143.0 MB |

**T1. Women at Glenn - 60 Seconds with Janet Lane**

- Good for: One-minute talking head to camera, 1080p, with NASA's own caption file next to it: transcription accuracy, caption timing, a ready-made Short.
- Local path: `test_media/golden/talking_head/nasa_60_seconds_janet_lane_1080p.mp4` (37 678 526 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/GRC-2018-CM-0183-10_Janet_Lane/GRC-2018-CM-0183-10_Janet_Lane~large.mp4>
- Page: <https://images.nasa.gov/details/GRC-2018-CM-0183-10_Janet_Lane> (NASA Image and Video Library)
- Creator: NASA Glenn Research Center's Imaging Technology Center
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA / Glenn Research Center
- Language: en
- SHA-256: `d61ba3d6e834f03cd1b35bb8d7bfa0c5879d7055fac438de069848de9feff28d`
- Measured silence (quieter than -45 dB for 2 s or more): none.
- Caption file: `test_media/golden/talking_head/nasa_60_seconds_janet_lane_1080p.vtt` (1696 bytes, SHA-256 `62324fb62952baf270be0e1c208c5b34a37183ebf37c7d2e9d8197785a3b3c58`), from <https://images-assets.nasa.gov/video/GRC-2018-CM-0183-10_Janet_Lane/GRC-2018-CM-0183-10_Janet_Lane.vtt>
- Notes: The ~large rendition (1080p) of the library item; the 86 MB original was not needed. Identifiable person: see the NASA note on publicity rights in section 4.

**T2. Bob Behnken discusses the SpaceX Demo-2 mission (DM-2 crew interview)**

- Good for: Five-minute interview answer, 720p, one speaker, with NASA's SRT captions (they keep the speaker's "uh"s): silence and filler removal, jump cuts, long-form captions. ALSO THE LONG-SILENCE CASE: silent for the first 11.3 s and the last 13.5 s.
- Local path: `test_media/golden/talking_head/nasa_behnken_demo2_mission_720p.mp4` (86 868 677 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/jsc2020m000131_Bob_Behnken_discusses_the_SpaceX_Demo-2_mission/jsc2020m000131_Bob_Behnken_discusses_the_SpaceX_Demo-2_mission~medium.mp4>
- Page: <https://images.nasa.gov/details/jsc2020m000131_Bob_Behnken_discusses_the_SpaceX_Demo-2_mission> (NASA Image and Video Library)
- Creator: NASA Johnson Space Center
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA / Johnson Space Center
- Language: en
- SHA-256: `cbdcb4348372b9ea5581fd223dda907749b4727604ea9898a38f430dff3d29a8`
- Measured silence (quieter than -45 dB for 2 s or more): 8 stretches, 41.5 s in all; the longest is 13.5 s, starting at 4:49.
- Caption file: `test_media/golden/talking_head/nasa_behnken_demo2_mission_720p.srt` (12593 bytes, SHA-256 `177553063a8f8ee551a46e8013af915ad39945af32075b56f1db8ddd0293863c`), from <https://images-assets.nasa.gov/video/jsc2020m000131_Bob_Behnken_discusses_the_SpaceX_Demo-2_mission/jsc2020m000131_Bob_Behnken_discusses_the_SpaceX_Demo-2_mission.srt>
- Notes: The ~medium rendition (720p); the original is 1080p and 706 MB. Identifiable person. The first caption starts at 13 s.

**T3. 'From Warp Drives to Tachyons' presented by Dr. Erin Macdonald at NASA Goddard (Goddard Engineering Colloquium, 1 August 2023)**

- Good for: A full one-hour lecture, 720p, with NASA's SRT: the stand-in for a Bayan-length recording (one recording to many outputs, Shorts from a long talk, chapters, long transcription). ALSO A DIFFICULT CASE: a variable-frame-rate meeting-style recording (r_frame_rate 1000/1, average about 30.01 fps) whose picture stands still for 15 s at 2:05, with mono sound and no colour tags.
- Local path: `test_media/golden/talking_head/nasa_goddard_colloquium_lecture_macdonald_720p_vfr.mp4` (149 943 810 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/20230801_B3_EC_From%20Warp%20Drives%20to%20Tachyons-Physics%20in%20Star%20Trek_Dr%20Erin%20Macdonald/20230801_B3_EC_From%20Warp%20Drives%20to%20Tachyons-Physics%20in%20Star%20Trek_Dr%20Erin%20Macdonald~orig.mp4>
- Page: <https://images.nasa.gov/details/20230801_B3_EC_From%20Warp%20Drives%20to%20Tachyons-Physics%20in%20Star%20Trek_Dr%20Erin%20Macdonald> (NASA Image and Video Library)
- Creator: NASA's Goddard Space Flight Center (speaker: Dr. Erin Macdonald; emcee: Dr. Ken Carpenter)
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA's Goddard Space Flight Center
- Language: en
- SHA-256: `1dc6250d66814494e61fbe8f84d4d7e824e491c0902c471f874d092c1eae103f`
- Measured silence (quieter than -45 dB for 2 s or more): 1 stretch, 14.4 s in all; the longest is 14.4 s, starting at 2:05.
- Measured frame timing: 111293 frames, 23 different gaps between frames, from 1.0 ms to 14985.0 ms (variable frame rate).
- Caption file: `test_media/golden/talking_head/nasa_goddard_colloquium_lecture_macdonald_720p_vfr.srt` (104627 bytes, SHA-256 `fbdd06be1b0ecbaa2a0e75cb90422403f98feee76ef192107dfb5177530ceb24`), from <https://images-assets.nasa.gov/video/20230801_B3_EC_From%20Warp%20Drives%20to%20Tachyons-Physics%20in%20Star%20Trek_Dr%20Erin%20Macdonald/20230801_B3_EC_From%20Warp%20Drives%20to%20Tachyons-Physics%20in%20Star%20Trek_Dr%20Erin%20Macdonald.srt>
- Notes: The original file of the item. The speaker is a guest, not NASA staff, and the slides may show third-party pictures (Star Trek): private tests only, do not publish extracts without checking. Identifiable people.

### 2. Podcast and two-person conversation

C1's caption file names the two speakers line by line. C2 is audio only; its transcript is on the episode page,
not downloaded. No podcast with two people on camera at 720p or better was found at a usable size (section 7).

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| C1 | `nasa_ksc_beutel_interviews_dutton_450p.mp4` | 2:25 | 800x450, 23.976 fps, h264 | aac, 2 ch | en | NASA media (not copyrighted in the US) | 19.8 MB |
| C2 | `nasa_podcast_small_steps_186_supercomputing.mp3` | 17:11 | none (audio only) | mp3, 2 ch | en | NASA media (not copyrighted in the US) | 23.8 MB |

**C1. KSC-08-S-00035: Allard Beutel interviews astronaut Jim Dutton (STS-124)**

- Good for: Two people in conversation (interviewer and guest), 2.5 minutes, 800x450 at 23.976 fps, with both speakers named in NASA's captions: speaker changes, an odd frame size and an NTSC film frame rate.
- Local path: `test_media/golden/conversation/nasa_ksc_beutel_interviews_dutton_450p.mp4` (20 762 155 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/ksc_053108_sts124_dutton/ksc_053108_sts124_dutton~orig.mp4>
- Page: <https://images.nasa.gov/details/ksc_053108_sts124_dutton> (NASA Image and Video Library)
- Creator: NASA Kennedy Space Center
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA / Kennedy Space Center
- Language: en
- SHA-256: `933e5ff89619b65ad1591549f02879eb17f1f0db062d8b313ead2bfe1c6f9626`
- Measured silence (quieter than -45 dB for 2 s or more): 1 stretch, 2.5 s in all; the longest is 2.5 s, starting at 2:23.
- Caption file: `test_media/golden/conversation/nasa_ksc_beutel_interviews_dutton_450p.vtt` (3670 bytes, SHA-256 `d370382a8b24a1b3093e936eb2b23908d4680dea59d64bea503cd4ab8807d343`), from <https://images-assets.nasa.gov/video/ksc_053108_sts124_dutton/ksc_053108_sts124_dutton.vtt>
- Notes: The original file of the item (2008, below 720p). Identifiable people.

**C2. Small Steps, Giant Leaps, episode 186: Supercomputing (10 November 2026)**

- Good for: Podcast-style conversation between a host and a guest, about 17 minutes, audio only: speaker turns, podcast cleanup, long transcription.
- Local path: `test_media/golden/conversation/nasa_podcast_small_steps_186_supercomputing.mp3` (25 004 779 bytes)
- Downloaded from: <https://traffic.megaphone.fm/NATIONALAERONAUTICSANDSPACEADMINISTRATION1474801934.mp3>
- Page: <https://www.nasa.gov/podcasts/small-steps-giant-leaps/episode-186-supercomputing/> (NASA podcast feed (https://www.nasa.gov/feeds/podcasts/small-steps-giant-leaps))
- Creator: NASA APPEL Knowledge Services
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA (Small Steps, Giant Leaps podcast)
- Language: en
- SHA-256: `bca36a7f968e0de55f075c5153d2cfe6e031d35a7ed23ba4ab65a7f633fa200c`
- Measured silence (quieter than -45 dB for 2 s or more): none.
- Notes: Audio is served by the podcast host megaphone.fm named in NASA's feed. The episode page carries a transcript (not downloaded). Any intro or outro music may be third-party material licensed to NASA. Not listened to.

### 3. Urdu and Hindi speech

All six are audio only. U1 and U2 are classical poetry (Ghalib), which is harder for speech recognition than
everyday Urdu. U3 is a modern story in verse and U4 a short prose story, both read by their author; U4 is the
closest to everyday Urdu. No Urdu or Hindi speech on video was found with a clear licence. None of the files comes
with a transcript.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| H1 | `librivox_premchand_do_sakhiyan_01_hindi.mp3` | 5:52 | none (audio only) | mp3, 1 ch | hi | Public domain | 5.4 MB |
| H2 | `librivox_panchatantra_07_hindi.mp3` | 2:14 | none (audio only) | mp3, 1 ch | hi | Public domain | 2.0 MB |
| U1 | `librivox_ghalib_dard_se_urdu.mp3` | 2:33 | none (audio only) | mp3, 2 ch | ur | Public domain | 2.3 MB |
| U2 | `librivox_ghalib_muddat_hui_hai_urdu.mp3` | 2:30 | none (audio only) | mp3, 2 ch | ur | Public domain | 2.3 MB |
| U3 | `ia_maqsood_hasni_sawal_ka_jawab_urdu.mp3` | 4:47 | none (audio only) | mp3, 2 ch | ur | CC BY-ND 3.0 | 11.0 MB |
| U4 | `ia_maqsood_hasni_taleem_aur_roti_urdu.mp3` | 4:55 | none (audio only) | mp3, 1 ch | ur | CC BY-ND 3.0 | 4.5 MB |

**H1. Do Sakhiyan by Premchand, part 1 (LibriVox recording, 2025)**

- Good for: Clear Hindi prose, one reader, about 6 minutes: Hindi transcription, Devanagari captions, silence removal.
- Local path: `test_media/golden/urdu_hindi/librivox_premchand_do_sakhiyan_01_hindi.mp3` (5 638 358 bytes)
- Downloaded from: <https://archive.org/download/dosakhiyan_2512_librivox/dosakhiyan_01_premchand_128kb.mp3>
- Page: <https://archive.org/details/dosakhiyan_2512_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Text: Premchand (1880-1936). Read in Hindi by Sonali Ekka for LibriVox.
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording, read by Sonali Ekka.
- Language: hi
- SHA-256: `a764fe87a6810db2be16de3b97739c2e30072043ea0f1dd3c9a617a4f9762533`

**H2. Panchatantra (Hindi translation by Jwala Prasad Mishra), section 07 (LibriVox recording, 2026)**

- Good for: A short Hindi story (2 minutes) by a different reader: a quick Hindi smoke test.
- Local path: `test_media/golden/urdu_hindi/librivox_panchatantra_07_hindi.mp3` (2 149 267 bytes)
- Downloaded from: <https://archive.org/download/panchatantra_2604_librivox/panchatantra_07_sharma_128kb.mp3>
- Page: <https://archive.org/details/panchatantra_2604_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Text: Vishnu Sharma, translated by Jwala Prasad Mishra. Read in Hindi by LibriVox volunteers.
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording.
- Language: hi
- SHA-256: `b8f31c4a2a82a98d53f7185ecc9800e3750f45fed3512e8549caa07274574c22`

**U1. Selected Ghazals of Ghalib: "Dardsay" (LibriVox recording, 2008)**

- Good for: Urdu speech, one reader, 2.5 minutes of classical poetry: Urdu transcription and right-to-left captions on hard vocabulary.
- Local path: `test_media/golden/urdu_hindi/librivox_ghalib_dard_se_urdu.mp3` (2 441 422 bytes)
- Downloaded from: <https://archive.org/download/ghazals_ghalib_0809_librivox/dardsay_ghalib.mp3>
- Page: <https://archive.org/details/ghazals_ghalib_0809_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Text: Mirza Ghalib (1797-1869). Read by Ahkam for LibriVox.
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording, read by Ahkam.
- Language: ur
- SHA-256: `cb3e41fc75f7862876b28f9cf63d03da46e97188d31f36e3c7f06534f5bbd3ac`
- Notes: Poetry, so word error rates will be worse than on everyday Urdu.

**U2. Selected Ghazals of Ghalib: "Mudathuihey" (LibriVox recording, 2008)**

- Good for: A second Urdu poetry reading (2.5 minutes) by the same reader, for a repeatable pair.
- Local path: `test_media/golden/urdu_hindi/librivox_ghalib_muddat_hui_hai_urdu.mp3` (2 408 622 bytes)
- Downloaded from: <https://archive.org/download/ghazals_ghalib_0809_librivox/mudathuihey_ghalib.mp3>
- Page: <https://archive.org/details/ghazals_ghalib_0809_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Text: Mirza Ghalib (1797-1869). Read by Ahkam for LibriVox.
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording, read by Ahkam.
- Language: ur
- SHA-256: `9b24f3ca156ce1a5e3eb829cb9ae8ddddb52db9159c4e581849124f7e90749d5`

**U3. Sawal Ka Jawab (a poetic Urdu story), October 2017**

- Good for: A modern Urdu story in verse, read by its author, about 5 minutes: Urdu transcription and caption tests on a different voice and microphone.
- Local path: `test_media/golden/urdu_hindi/ia_maqsood_hasni_sawal_ka_jawab_urdu.mp3` (11 487 269 bytes)
- Downloaded from: <https://archive.org/download/SawalKaJawab/sawal%20ka%20jawab.mp3>
- Page: <https://archive.org/details/SawalKaJawab> (Internet Archive (uploaded by the author))
- Creator: Maqsood Hasni (author and voice; the uploader account is the author's)
- Licence: CC BY-ND 3.0, <http://creativecommons.org/licenses/by-nd/3.0/>
- Attribution (required): "Sawal Ka Jawab" by Maqsood Hasni, CC BY-ND 3.0, https://archive.org/details/SawalKaJawab
- Language: ur
- SHA-256: `ca84e320afe965a49371254df08592b33fb960cc7c53ca5a57a5b7745792c536`
- Notes: No-derivatives licence: fine as a private test input, but an edited version must not be published or shared.

**U4. Taleem Aur Roti (a mini Urdu story), November 2017**

- Good for: Modern Urdu prose, a short story read by its author, about 5 minutes: the Urdu file closest to everyday speech; Urdu transcription and captions.
- Local path: `test_media/golden/urdu_hindi/ia_maqsood_hasni_taleem_aur_roti_urdu.mp3` (4 714 097 bytes)
- Downloaded from: <https://archive.org/download/TaleemAurRotionlineAudioConverter.com/taleem%20aur%20roti%20%28online-audio-converter.com%29.mp3>
- Page: <https://archive.org/details/TaleemAurRotionlineAudioConverter.com> (Internet Archive (uploaded by the author))
- Creator: Maqsood Hasni (author and voice; the uploader account is the author's)
- Licence: CC BY-ND 3.0, <http://creativecommons.org/licenses/by-nd/3.0/>
- Attribution (required): "Taleem Aur Roti" by Maqsood Hasni, CC BY-ND 3.0, https://archive.org/details/TaleemAurRotionlineAudioConverter.com
- Language: ur
- SHA-256: `26cad27dcdf80b3c48b2225f84e56f5e4dfd199f4a0763a54fdeeb40a18cfc30`
- Notes: No-derivatives licence: fine as a private test input, but an edited version must not be published or shared.

### 4. Quran recitation and Islamic audio

What is here, and what it is not:

- **Q1-Q5 are Quran recitation** by Aaqib Azeez, who uploads his own recitations to Wikimedia Commons as user
  Atcovi. Each file page says "Own work" and "I, the copyright holder of this work, hereby publish it under the
  following license". Q1 and Q5 are CC0; Q2, Q3 and Q4 are CC BY-SA 4.0. Q5 is a video of a live recitation in a
  mosque.
- **Q6 and Q7 are the adhan** (Q6 by the same reciter, voice only; Q7 a video in a mosque in Kazakhstan).
- **Q8 and Q9 are an English translation read aloud** (Pickthall, a LibriVox recording). They are speech, not
  recitation. Q8 matches Q1 and Q2 (Al-Fatiha); Q9 matches Q4 (Al-Qamar).
- **Q10 is a classical Arabic book on ethics read aloud** (LibriVox). It is the nearest clearly licensed thing to a
  religious lecture that was found. It is not a Bayan.
- **There is no Bayan and no nasheed** (section 7).

Nobody listened to these files during collection. They were checked with ffprobe only, so what each contains is
taken from its page.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| Q1 | `commons_al_fatiha_murattal_aaqib_azeez_cc0.mp3` | 0:59 | none (audio only) | mp3, 2 ch | ar | CC0 1.0 | 2.2 MB |
| Q2 | `commons_al_fatiha_mujawwad_aaqib_azeez.mp3` | 1:17 | none (audio only) | mp3, 2 ch | ar | CC BY-SA 4.0 | 1.3 MB |
| Q3 | `commons_al_zalzalah_murattal_aaqib_azeez.mp3` | 1:12 | none (audio only) | mp3, 2 ch | ar | CC BY-SA 4.0 | 2.7 MB |
| Q4 | `commons_al_qamar_mujawwad_aaqib_azeez.mp3` | 15:10 | none (audio only) | mp3, 2 ch | ar | CC BY-SA 4.0 | 15.3 MB |
| Q5 | `commons_surah_yusuf_1-22_live_recitation_720p.webm` | 14:30 | 1280x720, 30 fps, vp9 | opus, 2 ch | ar | CC0 1.0 | 100.5 MB |
| Q6 | `commons_adhan_aaqib_azeez.mp3` | 1:27 | none (audio only) | mp3, 2 ch | ar | CC BY-SA 4.0 | 1.4 MB |
| Q7 | `commons_adhan_in_shalqar_mosque_720p.webm` | 2:35 | 1280x720, 30 fps, vp8 | vorbis, 2 ch | ar | CC BY-SA 4.0 | 30.0 MB |
| Q8 | `librivox_pickthall_koran_001_the_opening_english.mp3` | 0:57 | none (audio only) | mp3, 1 ch | en | Public domain | 0.9 MB |
| Q9 | `librivox_pickthall_koran_054_the_moon_english.mp3` | 4:51 | none (audio only) | mp3, 1 ch | en | Public domain | 4.4 MB |
| Q10 | `librivox_almawardi_adab_al_din_07_arabic.mp3` | 6:12 | none (audio only) | mp3, 1 ch | ar | Public domain | 5.7 MB |

**Q1. Chapter 1, Al-Fatiha (Murattal) - Recitation of the Holy Qur'an**

- Good for: QURAN RECITATION, murattal (measured) style, 59 s: recognising and protecting recitation, verse captions for Al-Fatiha, muting any bed under recitation.
- Local path: `test_media/golden/quran_islamic/commons_al_fatiha_murattal_aaqib_azeez_cc0.mp3` (2 351 078 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/5/5f/Chapter_1%2C_Al-Fatiha_%28Murattal%29_-_Recitation_of_the_Holy_Qur%27an.mp3>
- Page: <https://commons.wikimedia.org/wiki/File:Chapter_1,_Al-Fatiha_(Murattal)_-_Recitation_of_the_Holy_Qur%27an.mp3> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi), reciter and uploader; own work
- Licence: CC0 1.0 (public domain dedication), <http://creativecommons.org/publicdomain/zero/1.0/deed.en>
- Attribution: Not required. Courtesy line: Recitation by Aaqib Azeez (Atcovi), Wikimedia Commons.
- Language: ar (Quran recitation, Hafs an Asim)
- SHA-256: `46fe21a5118957d52ac76f5a6a7fdd7e75d52e4a569619ae3e174a23ce5c82bc`
- Notes: Recited and released by the reciter himself. Treat as recitation: never under music, never cut mid-verse.

**Q2. Chapter 1, Al-Fatiha (Mujawwad) - Recitation of the Holy Qur'an**

- Good for: QURAN RECITATION, mujawwad (melodic) style of the same surah, 77 s: the pair with Q1 checks that both styles are recognised as recitation.
- Local path: `test_media/golden/quran_islamic/commons_al_fatiha_mujawwad_aaqib_azeez.mp3` (1 386 546 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/f/f6/Chapter_1%2C_Al-Fatiha_%28Mujawwad%29_-_Recitation_of_the_Holy_Qur%27an.mp3>
- Page: <https://commons.wikimedia.org/wiki/File:Chapter_1,_Al-Fatiha_(Mujawwad)_-_Recitation_of_the_Holy_Qur%27an.mp3> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi), reciter and uploader; own work
- Licence: CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0>
- Attribution (required): Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons
- Language: ar (Quran recitation, Hafs an Asim)
- SHA-256: `a819a37b86473f01d8f8ed477035bd737bde8530e6efc9486fe9448084bf0bdf`
- Measured silence (quieter than -45 dB for 2 s or more): 1 stretch, 2.2 s in all; the longest is 2.2 s, starting at 1:15.
- Notes: Share-alike: a published work that includes it must credit the reciter and carry the same licence. Treat as recitation.

**Q3. Chapter 99, Al-Zalzalah (Murattal) - Recitation of the Holy Qur'an**

- Good for: QURAN RECITATION of a short complete surah (8 verses), 72 s: verse identification and synchronised verse captions.
- Local path: `test_media/golden/quran_islamic/commons_al_zalzalah_murattal_aaqib_azeez.mp3` (2 870 392 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/a/a7/Chapter_99%2C_Al-Zalzalah_%28Murattal%29_-_Recitation_of_the_Holy_Qur%27an.mp3>
- Page: <https://commons.wikimedia.org/wiki/File:Chapter_99,_Al-Zalzalah_(Murattal)_-_Recitation_of_the_Holy_Qur%27an.mp3> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi), reciter and uploader; own work
- Licence: CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0>
- Attribution (required): Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons
- Language: ar (Quran recitation, Hafs an Asim)
- SHA-256: `ce6e1204509fe369982c93d0ef45d4a85816cd642f41ca15e6fdd648a7c1ed06`
- Notes: Share-alike. Treat as recitation.

**Q4. Chapter 54, Al-Qamar (Mujawwad) - Recitation of the Holy Qur'an**

- Good for: QURAN RECITATION, a long one (15 minutes, 55 verses): silence removal and automatic cuts must leave it whole; long verse-caption alignment. The measurement found no stretch quieter than -45 dB for 2 s.
- Local path: `test_media/golden/quran_islamic/commons_al_qamar_mujawwad_aaqib_azeez.mp3` (15 992 097 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/b/bc/Chapter_54%2C_Al-Qamar_%28Mujawwad%29_-_Recitation_of_the_Holy_Qur%27an.mp3>
- Page: <https://commons.wikimedia.org/wiki/File:Chapter_54,_Al-Qamar_(Mujawwad)_-_Recitation_of_the_Holy_Qur%27an.mp3> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi), reciter and uploader; own work
- Licence: CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0>
- Attribution (required): Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons
- Language: ar (Quran recitation, Hafs an Asim)
- SHA-256: `955cf7dc406213d4b825fea22bc5bd565e143ce35cb73649a3180708eadd631e`
- Measured silence (quieter than -45 dB for 2 s or more): none.
- Notes: Share-alike. Treat as recitation.

**Q5. Live recitation of Surah Yusuf, verses 1 - 22 in Hafs an Asim (West End Islamic Center, Richmond, Virginia), 5 July 2025**

- Good for: QURAN RECITATION ON VIDEO, 14.5 minutes, live in a mosque: the Islamic golden project's main clip (protect recitation, verse captions synchronised with picture, no automatic cuts).
- Local path: `test_media/golden/quran_islamic/commons_surah_yusuf_1-22_live_recitation_720p.webm` (105 400 552 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/transcoded/3/39/Live_recitation_of_Surah_Yusuf%2C_verses_1_-_22_in_Hafs_an_Asim.webm/Live_recitation_of_Surah_Yusuf%2C_verses_1_-_22_in_Hafs_an_Asim.webm.720p.vp9.webm>
- Page: <https://commons.wikimedia.org/wiki/File:Live_recitation_of_Surah_Yusuf,_verses_1_-_22_in_Hafs_an_Asim.webm> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi), reciter and uploader; own work
- Licence: CC0 1.0 (public domain dedication), <http://creativecommons.org/publicdomain/zero/1.0/deed.en>
- Attribution: Not required. Courtesy line: Recitation by Aaqib Azeez (Atcovi), Wikimedia Commons.
- Language: ar (Quran recitation, Hafs an Asim)
- SHA-256: `53da88d3d258254eb8ca33d91869b5dcca9ef32fa92b6c32599bb2a672a62e41`
- Measured silence (quieter than -45 dB for 2 s or more): 1 stretch, 2.2 s in all; the longest is 2.2 s, starting at 5:13.
- Notes: This is Wikimedia's 720p VP9 rendition of the file; the original upload is 1080p and 248 MB. Shows the reciter (who published it) and possibly other people in the mosque.

**Q6. The Adhan - Muslim Call to Prayer - Aaqib Azeez**

- Good for: ADHAN, voice only, 87 s: Islamic vocal audio that is neither speech nor recitation nor music; checks that it is not treated as a music bed.
- Local path: `test_media/golden/quran_islamic/commons_adhan_aaqib_azeez.mp3` (1 448 294 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/7/7d/The_Adhan_-_Muslim_Call_to_Prayer_-_Aaqib_Azeez.mp3>
- Page: <https://commons.wikimedia.org/wiki/File:The_Adhan_-_Muslim_Call_to_Prayer_-_Aaqib_Azeez.mp3> (Wikimedia Commons)
- Creator: Aaqib Azeez (Wikimedia Commons user Atcovi); own work
- Licence: CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0>
- Attribution (required): Adhan by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons
- Language: ar (adhan)
- SHA-256: `0faa59e2028bbb2f60a670b53ec89ffcf628f3c195b43fb41d9bdbc99000c1b3`
- Notes: Not a nasheed and not a background bed. Share-alike.

**Q7. Adhan in Shalqar mosque (Matey Qoqanuly mosque, Shalkar, Kazakhstan), 27 December 2014**

- Good for: Video of the adhan at a mosque in Kazakhstan (as its page describes it), 2.5 minutes, 720p WebM (VP8 / Vorbis): mosque footage with live sound, WebM import.
- Local path: `test_media/golden/quran_islamic/commons_adhan_in_shalqar_mosque_720p.webm` (31 501 823 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/4/4f/Adhan_in_Shalqar_mosque.webm>
- Page: <https://commons.wikimedia.org/wiki/File:Adhan_in_Shalqar_mosque.webm> (Wikimedia Commons)
- Creator: Esetok (Wikimedia Commons user); own work
- Licence: CC BY-SA 4.0, <https://creativecommons.org/licenses/by-sa/4.0>
- Attribution (required): Video by Esetok, CC BY-SA 4.0, via Wikimedia Commons
- Language: ar (adhan)
- SHA-256: `0e711594149d8b5aef3bfa759b6861fffddb201053febae4d6f20df110f5421c`
- Measured frame timing: 4651 frames, every gap between 33.0 and 34.0 ms (constant frame rate).
- Notes: Share-alike. Not watched: people in the mosque may be recognisable.

**Q8. The Meaning of the Glorious Koran (Pickthall), Surah 001: The Opening (LibriVox recording, 2008)**

- Good for: English TRANSLATION of Al-Fatiha read aloud (57 s). It is NOT recitation: it pairs with Q1 and Q2 to check that recitation is protected while a spoken translation is treated as speech, and for translation captions.
- Local path: `test_media/golden/quran_islamic/librivox_pickthall_koran_001_the_opening_english.mp3` (919 854 bytes)
- Downloaded from: <https://archive.org/download/meaning_glorious_koran_0810_librivox/koran_01_pickthall.mp3>
- Page: <https://archive.org/details/meaning_glorious_koran_0810_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Translation: Mohammed Marmaduke Pickthall (1875-1936). Read in English by LibriVox volunteers (the reader is named on the LibriVox catalogue page, which was not opened).
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording.
- Language: en
- SHA-256: `e6246413711d36bd466160b4e68a90909e3356d31aa27663168420e68e2abdd3`
- Notes: Pickthall's English, not the Kanzul Iman translation the app shows.

**Q9. The Meaning of the Glorious Koran (Pickthall), Surah 054: The Moon (LibriVox recording, 2008)**

- Good for: English TRANSLATION of Surah Al-Qamar read aloud (about 5 minutes). NOT recitation: the pair of Q4 (the Arabic recitation of the same surah).
- Local path: `test_media/golden/quran_islamic/librivox_pickthall_koran_054_the_moon_english.mp3` (4 661 550 bytes)
- Downloaded from: <https://archive.org/download/meaning_glorious_koran_0810_librivox/koran_54_pickthall.mp3>
- Page: <https://archive.org/details/meaning_glorious_koran_0810_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Translation: Mohammed Marmaduke Pickthall (1875-1936). Read in English by LibriVox volunteers (the reader is named on the LibriVox catalogue page, which was not opened).
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording.
- Language: en
- SHA-256: `cef78d4665e541283f0b14ab2dce0a460b26a064c8c018fbe05146ed7c0b3770`
- Notes: Pickthall's English, not Kanzul Iman.

**Q10. Kitab Adab al-Dunya w'al-Din by al-Mawardi, section 07: chapter three, Adab al-Din, part 3 (LibriVox recording, 2011)**

- Good for: Arabic religious prose read aloud (about 6 minutes), a classical Islamic ethics text: the nearest clearly licensed thing to an Islamic lecture; Arabic speech that is not recitation.
- Local path: `test_media/golden/quran_islamic/librivox_almawardi_adab_al_din_07_arabic.mp3` (5 945 518 bytes)
- Downloaded from: <https://archive.org/download/kitab_adab_dunya_1107_librivox/adabaldunyawaldin_07_almawardi.mp3>
- Page: <https://archive.org/details/kitab_adab_dunya_1107_librivox> (LibriVox (hosted by the Internet Archive))
- Creator: Text: Abu al-Hasan al-Mawardi (d. 1058). Read in Arabic by Youssef Safiljil for LibriVox.
- Licence: Public domain (LibriVox recording), <https://librivox.org/pages/public-domain/>
- Attribution: Not required. Courtesy line: LibriVox recording, read by Youssef Safiljil.
- Language: ar
- SHA-256: `a2912c98708a4807a3dd661db9d7a967c3ed4cfdb04fab3181d2405cb860b08c`
- Notes: NOT a Bayan: a book reading in Arabic, no audience, no Urdu. Whether it quotes Quran verses was not checked by listening.

### 5. B-roll

Mosques and Islamic architecture (B1, B2, B7, B8, B9, and Q7 in the folder above), nature (B3), a city street
(B4), hands at work (B5) and a book (B6). The eight Mixkit and Coverr clips (B1-B8) have no sound, and neither
site names the person who shot a clip. They are the files that must never be passed on as files.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| B1 | `mixkit_4312_mosque_during_the_night_1080p.mp4` | 0:08 | 1920x1080, 30 fps, h264 | no | none | Mixkit Free License | 22.2 MB |
| B2 | `mixkit_4311_ancient_mosque_1080p.mp4` | 0:10 | 1920x1080, 30 fps, h264 | no | none | Mixkit Free License | 29.2 MB |
| B3 | `mixkit_2213_waterfall_in_forest_4k.mp4` | 0:15 | 3840x2160, 23.976 fps, h264 | no | none | Mixkit Free License | 68.5 MB |
| B4 | `mixkit_4000_busy_street_in_the_city_1080p.mp4` | 0:13 | 1920x1080, 30 fps, h264 | no | none | Mixkit Free License | 40.0 MB |
| B5 | `mixkit_1781_typing_on_a_laptop_1080p.mp4` | 0:12 | 1920x1080, 23.976 fps, h264 | no | none | Mixkit Free License | 38.4 MB |
| B6 | `mixkit_3819_book_being_leafed_through_720p.mp4` | 0:17 | 1280x720, 23.976 fps, h264 | no | none | Mixkit Free License | 5.3 MB |
| B7 | `coverr_mosque_in_turkey_1080p.mp4` | 0:31 | 1920x1080, 25 fps, h264 | no | none | Coverr licence | 16.6 MB |
| B8 | `coverr_mosque_in_london_1080p.mp4` | 0:20 | 1920x1080, 24 fps, h264 | no | none | Coverr licence | 10.8 MB |
| B9 | `commons_hajj_tawaf_2007_352p.ogv` | 0:20 | 640x352, 23.976 fps, theora | vorbis, 2 ch | none | CC BY-SA 2.5 | 6.5 MB |

**B1. Mosque during the night**

- Good for: Mosque b-roll at night, 8 s, 1080p 30 fps: Islamic b-roll under narration, low-light footage.
- Local path: `test_media/golden/broll/mixkit_4312_mosque_during_the_night_1080p.mp4` (23 322 271 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/4312/4312-1080.mp4>
- Page: <https://mixkit.co/free-stock-video/mosque-during-the-night-4312/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `faad6dd1c2350288c8d77e996c05845219329669635b130369260c7703373e90`
- Notes: Keep out of any public repository or asset pack.

**B2. Ancient mosque**

- Good for: Islamic architecture b-roll in daylight, 10 s, 1080p 30 fps.
- Local path: `test_media/golden/broll/mixkit_4311_ancient_mosque_1080p.mp4` (30 601 453 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/4311/4311-1080.mp4>
- Page: <https://mixkit.co/free-stock-video/ancient-mosque-4311/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `6bd1f9deab942e506b9f5cb2491d9ae96462fe014aa6161de711be214b506aa4`
- Notes: Keep out of any public repository or asset pack.

**B3. Waterfall in forest**

- Good for: Nature b-roll, 15 s, 3840x2160 at 23.976 fps: a second, small 4K clip for proxies and scaling.
- Local path: `test_media/golden/broll/mixkit_2213_waterfall_in_forest_4k.mp4` (71 851 631 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/2213/2213-2160.mp4>
- Page: <https://mixkit.co/free-stock-video/waterfall-in-forest-2213/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `ae0b6d5ae2d87d11d346d775f29596c4f55d984851d2cc9cc6ff5b9ba1c8d569`
- Notes: Keep out of any public repository or asset pack.

**B4. Busy street in the city**

- Good for: City b-roll, a busy street with a crosswalk (as the page describes it), 13 s, 1080p 30 fps.
- Local path: `test_media/golden/broll/mixkit_4000_busy_street_in_the_city_1080p.mp4` (41 925 450 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/4000/4000-1080.mp4>
- Page: <https://mixkit.co/free-stock-video/busy-street-in-the-city-4000/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `559aa19e42b88c1184840109d4b50544e1996a057e01cee50757465aed93026d`
- Notes: Not watched: people in the street may be recognisable. Keep out of any public repository or asset pack.

**B5. Typing on a laptop, close up**

- Good for: Hands at work (typing), 12 s, 1080p 24 fps: cutaway b-roll, 24 fps in a 30 fps timeline.
- Local path: `test_media/golden/broll/mixkit_1781_typing_on_a_laptop_1080p.mp4` (40 259 484 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/1781/1781-1080.mp4>
- Page: <https://mixkit.co/free-stock-video/typing-on-a-laptop-close-up-1781/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `8457dadb3b68bcc8408aa506cdfa7a03043b6c41304f3a29ff9b51259f7c3133`
- Notes: Keep out of any public repository or asset pack.

**B6. Book being leafed through, seen in detail**

- Good for: Books b-roll (pages turning, macro), 17 s, the 720p download: mixed resolutions on one timeline.
- Local path: `test_media/golden/broll/mixkit_3819_book_being_leafed_through_720p.mp4` (5 556 859 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/3819/3819-720.mp4>
- Page: <https://mixkit.co/free-stock-video/book-being-leafed-through-seen-in-detail-3819/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `a8396be908931cf83355d1f3eaf6de2e913d719e57ba658f51caacf36cbe5d5c`
- Notes: The 1080p version (64 MB) was left out to save space. Keep out of any public repository or asset pack.

**B7. Mosque in Turkey**

- Good for: Slow-motion shot of people walking near a mosque, 31 s, 25 fps: mosque b-roll with people, a PAL frame rate.
- Local path: `test_media/golden/broll/coverr_mosque_in_turkey_1080p.mp4` (17 385 692 bytes)
- Downloaded from: <https://cdn.coverr.co/videos/coverr-mosque-in-turkey-6839/1080p.mp4?download=true>
- Page: <https://coverr.co/videos/mosque-in-turkey-fu6cylcfk6> (Coverr)
- Creator: Not named on the page (distributed by Coverr)
- Licence: Coverr licence (not an open licence; no redistribution of the raw file), <https://coverr.co/license>
- Attribution: Not required. Courtesy line: Video from Coverr.
- Language: none
- SHA-256: `0037840abe8cd45a33c8f36b260623c4817feb35236629f10286e9b5d0d38ae8`
- Notes: Uploaded to Coverr in 2019 (before its AI-generated section). People in the shot may be recognisable. Keep out of any public repository or asset pack.

**B8. Mosque in London**

- Good for: Still shot of a mosque in a city, 20 s, 24 fps: a locked-off architecture shot for titles and slow zooms.
- Local path: `test_media/golden/broll/coverr_mosque_in_london_1080p.mp4` (11 317 567 bytes)
- Downloaded from: <https://cdn.coverr.co/videos/coverr-mosque-in-london-6894/1080p.mp4?download=true>
- Page: <https://coverr.co/videos/mosque-in-london-1bj9tnypae> (Coverr)
- Creator: Not named on the page (distributed by Coverr)
- Licence: Coverr licence (not an open licence; no redistribution of the raw file), <https://coverr.co/license>
- Attribution: Not required. Courtesy line: Video from Coverr.
- Language: none
- SHA-256: `7d5ba798dd2c883698e1797874f77ebb78ef4d68de18cc5aaa2ec0ad68dffc5e`
- Notes: Uploaded to Coverr in 2019. Keep out of any public repository or asset pack.

**B9. Hajj: tawaf around the Kaaba, Mecca, 2007**

- Good for: Islamic b-roll: pilgrims circling the Kaaba, 20 s, 640x352 Ogg Theora: a low-resolution old clip to upscale, a second Theora file.
- Local path: `test_media/golden/broll/commons_hajj_tawaf_2007_352p.ogv` (6 799 053 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/6/67/Hajj.ogv>
- Page: <https://commons.wikimedia.org/wiki/File:Hajj.ogv> (Wikimedia Commons (transferred from Malayalam Wikipedia))
- Creator: Bluemangoa2z (as credited on the Commons page)
- Licence: CC BY-SA 2.5, <https://creativecommons.org/licenses/by-sa/2.5>
- Attribution (required): Video by Bluemangoa2z, CC BY-SA 2.5, via Wikimedia Commons
- Language: none (crowd sound)
- SHA-256: `3c4d8bd93f36637621e1d17e0bfd1c53de6167fb6ae3b9c2779ef4849bc26311`
- Notes: Share-alike. Low resolution (2007 footage). Moved from Malayalam Wikipedia to Commons by a bot in 2010; the description also credits the camera to a name in Malayalam script, and the older history was not traced.

### 6. Vertical 9:16

Four clips in 9:16. Only V3 is a full 1080x1920; V1 and V2 are 608x1080 as NASA published them and V4 is
720x1280. V1 has speech and captions; V2 has music only, starting after 15 seconds of silence; V3 and V4 have
no sound.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| V1 | `nasa_artemis2_avatar_vertical_608x1080.mp4` | 1:16 | 608x1080, 30 fps, h264 | aac, 2 ch | en | NASA media (not copyrighted in the US) | 46.6 MB |
| V2 | `nasa_eus_dome_progress_vertical_608x1080.mp4` | 0:55 | 608x1080, 30 fps, h264 | aac, 2 ch | none | NASA media (not copyrighted in the US) | 34.0 MB |
| V3 | `mixkit_1164_waves_in_the_water_1080x1920.mp4` | 0:21 | 1080x1920, 23.976 fps, h264 | no | none | Mixkit Free License | 68.6 MB |
| V4 | `mixkit_1170_sun_over_palm_trees_vertical_720p.mp4` | 0:34 | 720x1280, 23.976 fps, h264 | no | none | Mixkit Free License | 10.1 MB |

**V1. Artemis II Science - AVATAR Vertical Video**

- Good for: Finished vertical 9:16 clip with speech (76 s) and NASA's SRT: Shorts import, vertical captions, safe areas.
- Local path: `test_media/golden/vertical/nasa_artemis2_avatar_vertical_608x1080.mp4` (48 827 564 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/Artemis%20II%20Science%20-%20AVATAR%20Vertical%20Video/Artemis%20II%20Science%20-%20AVATAR%20Vertical%20Video~large.mp4>
- Page: <https://images.nasa.gov/details/Artemis%20II%20Science%20-%20AVATAR%20Vertical%20Video> (NASA Image and Video Library)
- Creator: NASA Headquarters
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA
- Language: en
- SHA-256: `0e2df0ee56dbafb0859f6800d1cf01d6848389057c81414c33e3cdb8b3aa5f94`
- Caption file: `test_media/golden/vertical/nasa_artemis2_avatar_vertical_608x1080.srt` (1693 bytes, SHA-256 `ded8be7a189e21058519be186d383c64f08ce7c0a48ed08232f54f3e3fa66217`), from <https://images-assets.nasa.gov/video/Artemis%20II%20Science%20-%20AVATAR%20Vertical%20Video/Artemis%20II%20Science%20-%20AVATAR%20Vertical%20Video.srt>
- Notes: 608x1080, the size NASA published (the original file has the same frame size). May contain music.

**V2. EUS STA FWD Dome Progress - Vertical**

- Good for: Vertical 9:16 b-roll of rocket hardware being built (55 s) with a music track: Shorts b-roll, vertical reframing checks, a silent 15-second start.
- Local path: `test_media/golden/vertical/nasa_eus_dome_progress_vertical_608x1080.mp4` (35 689 189 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/SLS-5321_MSFC_EUS%20STA%20FWD%20Dome%20Progress%20Vertical%20VOTY%202025%20Entry/SLS-5321_MSFC_EUS%20STA%20FWD%20Dome%20Progress%20Vertical%20VOTY%202025%20Entry~large.mp4>
- Page: <https://images.nasa.gov/details/SLS-5321_MSFC_EUS%20STA%20FWD%20Dome%20Progress%20Vertical%20VOTY%202025%20Entry> (NASA Image and Video Library)
- Creator: NASA / Sam Lott and Brandon Hancock (Marshall Space Flight Center)
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA / Sam Lott and Brandon Hancock
- Language: none (music only)
- SHA-256: `45827cd393e8af410369cd9a0d3f7ee3e63082235653f6fc5d647afee37a9cde`
- Measured silence (quieter than -45 dB for 2 s or more): 1 stretch, 15.0 s in all; the longest is 15.0 s, starting at 0:00.
- Notes: The ~large rendition (608x1080). NASA's caption file for it says only "{music}", so the sound is music (possibly licensed to NASA by a third party); it starts after 15 s of silence. The original is 2160x3840 and 219 MB, a ready 4K vertical if one is wanted later.

**V3. Waves in the water (vertical)**

- Good for: Vertical 9:16 background, listed as 1080x1920, 21 s, 24 fps: Shorts backgrounds, text over footage.
- Local path: `test_media/golden/vertical/mixkit_1164_waves_in_the_water_1080x1920.mp4` (71 891 081 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/1164/1164-1080.mp4>
- Page: <https://mixkit.co/free-stock-video/waves-in-the-water-1164/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `e29282ba841801104cdb363370e789ad6432b36cca8861f30981da3c605138e9`
- Notes: Keep out of any public repository or asset pack.

**V4. Sun setting or rising over palm trees (vertical)**

- Good for: Vertical 9:16 nature clip, 34 s, the smaller (720p-class) download: upscaling a vertical clip to 1080x1920.
- Local path: `test_media/golden/vertical/mixkit_1170_sun_over_palm_trees_vertical_720p.mp4` (10 547 980 bytes)
- Downloaded from: <https://assets.mixkit.co/videos/1170/1170-720.mp4>
- Page: <https://mixkit.co/free-stock-video/sun-setting-or-rising-over-palm-trees-1170/> (Mixkit)
- Creator: Not named on the page (distributed by Mixkit / Envato)
- Licence: Mixkit Stock Video Free License (not an open licence; no redistribution as stock), <https://mixkit.co/license/#videoFree>
- Attribution: Not required. Courtesy line: Video from Mixkit.
- Language: none
- SHA-256: `60f2d7c5285056a4a2dfc908173b172217c1804188f55af708d53df30c4e9715`
- Notes: The 1080x1920 version is 104 MB and was left out. Keep out of any public repository or asset pack.

### 7. Screen recording and tutorial

Two screen recordings of the Wikipedia interface. S1 is sharp and modern (1440p, 60 fps, VP9 with 4:4:4 colour,
which is itself an unusual format to decode). S2 is old and small (800x600, Ogg Theora) with a spoken tutorial.
Whether S1's sound is speech or only interface sound was not checked by listening.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| S1 | `commons_how_to_make_a_wikilink_1440p.webm` | 1:24 | 2560x1440, 60 fps, vp9 | opus, 2 ch | not confirmed | CC BY 3.0 | 15.7 MB |
| S2 | `commons_citing_sources_tutorial_part1_600p.ogv` | 2:01 | 800x600, 29.97 fps, theora | vorbis, 2 ch | en | CC BY-SA 3.0 | 5.8 MB |

**S1. How to make a wikilink (tutorial on linking text)**

- Good for: Screen recording of a web interface, 84 s, 2560x1440 at 60 fps, VP9 with 4:4:4 colour and Opus sound: sharp text after scaling, zoom-ins on the screen, a frame above 1080p, an unusual pixel format (yuv444p).
- Local path: `test_media/golden/screen_recording/commons_how_to_make_a_wikilink_1440p.webm` (16 483 357 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/0/0a/How_to_make_a_wikilink.webm>
- Page: <https://commons.wikimedia.org/wiki/File:How_to_make_a_wikilink.webm> (Wikimedia Commons)
- Creator: Psypherium (Wikimedia Commons user)
- Licence: CC BY 3.0, <https://creativecommons.org/licenses/by/3.0>
- Attribution (required): Screencast by Psypherium, CC BY 3.0, via Wikimedia Commons
- Language: not confirmed (the sound track is not silent; nobody listened)
- SHA-256: `043c7d193fe030f10c271f60b0f9845a7f0833a4fa6f152d1c0493a8ffc364cc`
- Measured silence (quieter than -45 dB for 2 s or more): 5 stretches, 17.5 s in all; the longest is 5.6 s, starting at 1:18.
- Measured frame timing: 5044 frames, every gap between 16.0 and 17.0 ms (constant frame rate).
- Notes: Shows the Wikipedia interface (Wikipedia marks belong to the Wikimedia Foundation).

**S2. Citing sources tutorial, part 1**

- Good for: Narrated tutorial (screen and slides), 2 minutes, 800x600 Ogg Theora / Vorbis: tutorial-style edits (zoom, callouts, captions) and an old container and codec.
- Local path: `test_media/golden/screen_recording/commons_citing_sources_tutorial_part1_600p.ogv` (6 042 335 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/2/2c/Citing_sources_tutorial%2C_part_1.ogv>
- Page: <https://commons.wikimedia.org/wiki/File:Citing_sources_tutorial,_part_1.ogv> (Wikimedia Commons)
- Creator: Sage Ross (Wikimedia Foundation, Public Policy Initiative); own work
- Licence: CC BY-SA 3.0 (also offered under GFDL), <https://creativecommons.org/licenses/by-sa/3.0>
- Attribution (required): Tutorial by Sage Ross, CC BY-SA 3.0, via Wikimedia Commons
- Language: en
- SHA-256: `20e2d700cc11d44a5ec81934d4f6a8afb6b1a9d491c4c0c7a9e7b085382e188b`
- Notes: Share-alike. Shows the Wikipedia interface.

### 8. Music beds (generic music, NOT for Islamic videos)

**Generic instrumental music. NOT for Islamic videos** (owner's rules R15 and Q14: no ordinary music in Islamic
videos). These three exist only so that ducking, fades and loudness can be tested in non-Islamic golden projects.
No vocal-only nasheed with a CC0 or CC BY licence was found.

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| M1 | `commons_musopen_satie_gymnopedie_no1_piano.ogg` | 3:04 | none (audio only) | vorbis, 2 ch | none | Public domain | 3.5 MB |
| M2 | `commons_kevin_macleod_monkeys_spinning_monkeys.ogg` | 2:05 | none (audio only) | vorbis, 2 ch | none | CC BY 3.0 | 1.7 MB |
| M3 | `commons_goedhart_debussy_clair_de_lune_piano.ogg` | 5:04 | none (audio only) | vorbis, 2 ch | none | CC BY 3.0 | 15.0 MB |

**M1. Erik Satie: Gymnopedie No. 1 (Lent et douloureux), piano**

- Good for: GENERIC MUSIC BED (NOT for Islamic videos): slow solo piano, 3 minutes: ducking under speech, fades, loudness normalisation.
- Local path: `test_media/golden/music/commons_musopen_satie_gymnopedie_no1_piano.ogg` (3 696 351 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/9/90/Erik_Satie_-_gymnopedies_-_la_1_ere._lent_et_douloureux.ogg>
- Page: <https://commons.wikimedia.org/wiki/File:Erik_Satie_-_gymnopedies_-_la_1_ere._lent_et_douloureux.ogg> (Wikimedia Commons (recording from Musopen))
- Creator: Composer: Erik Satie (1866-1925). Performer: Robin Alciatore, for Musopen (about 2008).
- Licence: Public domain (released by Musopen), <https://commons.wikimedia.org/wiki/File:Erik_Satie_-_gymnopedies_-_la_1_ere._lent_et_douloureux.ogg>
- Attribution: Not required. Musopen asks, as a courtesy, to be credited in commercial or derived works and that the recording is not sold on its own: "Music: Musopen (Robin Alciatore, piano)".
- Language: none (instrumental)
- SHA-256: `419e37656856224227086df32d6d481a00a738961e08fca9f6147e472beea53e`
- Notes: Ordinary instrumental music. Under the owner's rule it must not be used in Islamic videos.

**M2. Monkeys Spinning Monkeys**

- Good for: GENERIC MUSIC BED (NOT for Islamic videos): bright, busy, loopable, 2 minutes: ducking against dense music, beat-aware cuts.
- Local path: `test_media/golden/music/commons_kevin_macleod_monkeys_spinning_monkeys.ogg` (1 768 708 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/4/47/Kevin_MacLeod_~_Monkeys_Spinning_Monkeys.ogg>
- Page: <https://commons.wikimedia.org/wiki/File:Kevin_MacLeod_~_Monkeys_Spinning_Monkeys.ogg> (Wikimedia Commons (track from incompetech.com))
- Creator: Kevin MacLeod (incompetech.com)
- Licence: CC BY 3.0 (the Commons page also lists CC BY 4.0), <https://creativecommons.org/licenses/by/3.0>
- Attribution (required): "Monkeys Spinning Monkeys" Kevin MacLeod (incompetech.com), licensed under Creative Commons: By Attribution 3.0, http://creativecommons.org/licenses/by/3.0/
- Language: none (instrumental)
- SHA-256: `11af354e68a4a1eea2474ff2d277dc8b7a6bb82679ab53b755ca3ee2b83972fd`
- Notes: Ordinary instrumental music; attribution is a licence condition if it is ever published.

**M3. Claude Debussy: Clair de lune (Suite bergamasque), piano, 2011**

- Good for: GENERIC MUSIC BED (NOT for Islamic videos): 5 minutes of quiet piano with a wide dynamic range: ducking and loudness on music that is itself very soft and then loud.
- Local path: `test_media/golden/music/commons_goedhart_debussy_clair_de_lune_piano.ogg` (15 740 765 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/b/be/Clair_de_lune_%28Claude_Debussy%29_Suite_bergamasque.ogg>
- Page: <https://commons.wikimedia.org/wiki/File:Clair_de_lune_(Claude_Debussy)_Suite_bergamasque.ogg> (Wikimedia Commons (recording from the performer's SoundCloud page))
- Creator: Composer: Claude Debussy (1862-1918). Performer: Laurens Goedhart.
- Licence: CC BY 3.0 (performance); the composition is in the public domain, <https://creativecommons.org/licenses/by/3.0>
- Attribution (required): "Clair de lune" (Debussy) performed by Laurens Goedhart, CC BY 3.0, via Wikimedia Commons
- Language: none (instrumental)
- SHA-256: `2f7a1e833f4e2408d9d1b893131863d790ba75cd5fbcf81292dc5ed6f25918fe`
- Notes: Ordinary instrumental music; attribution is a licence condition if it is ever published.

### 9. Difficult cases

The hard cases that were asked for, and where each one is:

| Wanted | File | What makes it hard |
|---|---|---|
| A noisy recording | D4 | Apollo 13 space-to-ground radio from 1970. Not listened to; the measurement found no stretch quieter than -45 dB for 2 s |
| A variable-frame-rate phone clip | D3 | A real phone clip: 9 different gaps between frames, 25.1 to 41.7 ms. Only 320x240. |
| (the same, long) | T3 in `talking_head/` | One hour, meeting-style recording: 23 different gaps between frames, from 1 ms to 14 985 ms (the picture stands still for 15 s at 2:05) |
| An HDR or 10-bit clip | D6, D2 | D6 is 10-bit AV1; D2 is 12-bit ProRes 4444 with alpha. Neither is tagged HDR. **No true HDR clip** (section 7) |
| A 4K clip | D1, and B3 in `broll/` | D1 is 3840x2160 at 59.94 fps for 2.5 minutes; B3 is 3840x2160 at 23.976 fps for 15 s |
| A clip with a long silence | T2 and T3 in `talking_head/`, V2 in `vertical/` | T2: 11.3 s silent at the start, 13.5 s at the end; T3: 14.4 s at 2:05; V2: the first 15 s |

Other awkward properties that turned up in the collection and are worth a test each: a square 1:1 frame (D5),
5.1 sound (O1), VP9 with 4:4:4 colour at 1440p and 60 fps (S1), Ogg Theora (S2, B9), VP8 and VP9 in WebM (Q7, Q5),
a frame larger than 4K (D2, 4224x2376), 800x450 at 23.976 fps (C1), full-range `yuvj420p` (D3), mono sound (T3,
D3 and five of the LibriVox files), and video with no audio stream at all (B1-B8, V3, V4, D2, D6).

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| D1 | `nasa_demo2_walkout_4k_5994fps.mp4` | 2:32 | 3840x2160, 59.94 fps, h264 | aac, 2 ch | none | NASA media (not copyrighted in the US) | 192.1 MB |
| D2 | `netflix_sol_levante_leaves_prores4444_12bit.mov` | 0:06 | 4224x2376, 24 fps, prores, 12-bit | no | none | CC BY 4.0 | 22.4 MB |
| D3 | `ia_maiki_incense_smoke_phone_vfr_240p.mp4` | 0:21 | 320x240, 30.003 fps (variable), h264 | aac, 1 ch | none | CC0 1.0 | 2.1 MB |
| D4 | `commons_apollo13_houston_weve_had_a_problem_noisy.ogg` | 2:59 | none (audio only) | vorbis, 2 ch | en | Public domain | 3.5 MB |
| D5 | `nasa_minute_2026-03-13_square_1080.mp4` | 1:27 | 1080x1080, 30 fps, h264 | aac, 2 ch | en | NASA media (not copyrighted in the US) | 53.7 MB |
| D6 | `netflix_sparks_av1_10bit_1080p.mp4` | 9:11 | 1920x1080, 25 fps, av1, 10-bit | no | none | CC BY-NC-ND 4.0 | 60.1 MB |

**D1. SpaceX Demo-2 Walkout (handheld camera, 4K)**

- Good for: DIFFICULT CASE, 4K: 3840x2160 at 59.94 fps, handheld, 2.5 minutes: proxy creation, playback on 8 GB, stabilisation, 60 to 30 fps conforming.
- Local path: `test_media/golden/difficult/nasa_demo2_walkout_4k_5994fps.mp4` (201 428 747 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/KSC-20200530-MH-AJW02-0003-SpaceX_Demo-2_Walkout_Hallway_and_C7_Exit_4K/KSC-20200530-MH-AJW02-0003-SpaceX_Demo-2_Walkout_Hallway_and_C7_Exit_4K~orig.mp4>
- Page: <https://images.nasa.gov/details/KSC-20200530-MH-AJW02-0003-SpaceX_Demo-2_Walkout_Hallway_and_C7_Exit_4K> (NASA Image and Video Library)
- Creator: NASA Kennedy Space Center
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA / Kennedy Space Center
- Language: none (NASA's caption file says "[Ambient sounds]")
- SHA-256: `35df26d77567dd02c3fb37355a71211f9ce281275baa31ae2903a9449a100281`
- Measured frame timing: 9106 frames, every gap between 16.7 and 16.7 ms (constant frame rate).
- Notes: The original file of the item. Not watched: astronauts in SpaceX suits and company logos are likely in frame (third-party marks), and the people are identifiable.

**D2. Sol Levante (2020), working asset: cut 017, leaves layer**

- Good for: DIFFICULT CASE, high bit depth: ProRes 4444, 12-bit 4:4:4 with an alpha channel, 4224x2376, 6 seconds, no audio: decoding beyond 8-bit, alpha handling, larger-than-4K frames.
- Local path: `test_media/golden/difficult/netflix_sol_levante_leaves_prores4444_12bit.mov` (23 531 396 bytes)
- Downloaded from: <https://s3.amazonaws.com/download.opencontent.netflix.com/SolLevante/working_assets/Selected%20AE%20Project%20files/sollevante_comp_cut017/4kpv_01_017_leaves.mov>
- Page: <https://opencontent.netflix.com/> (Netflix Open Content (Sol Levante working assets))
- Creator: Netflix and Production I.G
- Licence: CC BY 4.0, <https://creativecommons.org/licenses/by/4.0/>
- Attribution (required): Sol Levante (2020) by Netflix and Production I.G, CC BY 4.0, https://opencontent.netflix.com/
- Language: none (no audio)
- SHA-256: `96182ffd1ebf3b119c5d8c728e5f4146616cef576cb30dae476ab7b712887e09`
- Notes: Not HDR: the stream is tagged BT.709. It comes from the film's After Effects working files, so it is one layer of a shot, not a finished shot.

**D3. vid_20210825_155704 (smoke "dripping" off a stick of burning incense)**

- Good for: DIFFICULT CASE, variable frame rate: a phone clip, 21 s, 320x240, r_frame_rate 120/1 against an average of about 30 fps, full-range yuvj420p, mono sound: frame timing, audio sync, range handling.
- Local path: `test_media/golden/difficult/ia_maiki_incense_smoke_phone_vfr_240p.mp4` (2 179 234 bytes)
- Downloaded from: <https://archive.org/download/vid_20210825_155704/vid_20210825_155704.mp4>
- Page: <https://archive.org/details/vid_20210825_155704> (Internet Archive (uploaded by its maker))
- Creator: maiki (the uploader account is the creator's)
- Licence: CC0 1.0 (public domain dedication), <http://creativecommons.org/publicdomain/zero/1.0/>
- Attribution: Not required. Courtesy line: Video by maiki, CC0.
- Language: none (room sound)
- SHA-256: `d38e44518eae5b30dd3bc0d2aedbd3fe26d8d4a607a6d80c916b3a28e66c403d`
- Measured frame timing: 642 frames, 9 different gaps between frames, from 25.1 ms to 41.7 ms (variable frame rate).
- Notes: Very small frame; it is here for its timing, not its picture.

**D4. Apollo 13 space-to-ground communication after the oxygen tank rupture, 14 April 1970**

- Good for: DIFFICULT CASE, noisy recording: three minutes of space-to-ground radio speech from 1970: noise reduction, transcription on bad audio, loudness. Nobody listened to it during collection; the measurement found no stretch quieter than -45 dB for 2 s, which fits a constant noise floor.
- Local path: `test_media/golden/difficult/commons_apollo13_houston_weve_had_a_problem_noisy.ogg` (3 644 189 bytes)
- Downloaded from: <https://upload.wikimedia.org/wikipedia/commons/6/6f/Apollo13-wehaveaproblem.ogg>
- Page: <https://commons.wikimedia.org/wiki/File:Apollo13-wehaveaproblem.ogg> (Wikimedia Commons (NASA recording))
- Creator: NASA (space-to-ground recording; the Commons page names Jim Lovell as the speaker)
- Licence: Public domain (work of NASA, United States Government), <https://commons.wikimedia.org/wiki/File:Apollo13-wehaveaproblem.ogg>
- Attribution: Not required. Courtesy line: NASA.
- Language: en
- SHA-256: `fd0e3d47739d553bb0cf53fda782ddc3b410f1ae2b04323fb519a0d75a62308c`
- Measured silence (quieter than -45 dB for 2 s or more): none.

**D5. NASA Minute: March 13, 2026**

- Good for: DIFFICULT CASE, square 1:1 frame: a finished social news clip with narration (87 s) and NASA's SRT: non-16:9 sources, reframing square to vertical and to landscape.
- Local path: `test_media/golden/difficult/nasa_minute_2026-03-13_square_1080.mp4` (56 345 593 bytes)
- Downloaded from: <https://images-assets.nasa.gov/video/NASA%20Minute%20March%2013%2C%202026/NASA%20Minute%20March%2013%2C%202026~large.mp4>
- Page: <https://images.nasa.gov/details/NASA%20Minute%20March%2013%2C%202026> (NASA Image and Video Library)
- Creator: NASA Headquarters
- Licence: NASA media (generally not subject to copyright in the United States; NASA media usage guidelines apply), <https://www.nasa.gov/nasa-brand-center/images-and-media/>
- Attribution (required): Credit: NASA
- Language: en
- SHA-256: `f41a2d6311bb8027599302eeaa3a397e5de264fa5e40b48bdf0da1ca47a83b2d`
- Caption file: `test_media/golden/difficult/nasa_minute_2026-03-13_square_1080.srt` (3044 bytes, SHA-256 `38f817f5cd8f6d30f52b3e1ad4a494315b34cc18c98658846ff2c269a1c80ba5`), from <https://images-assets.nasa.gov/video/NASA%20Minute%20March%2013%2C%202026/NASA%20Minute%20March%2013%2C%202026.srt>
- Notes: The ~large rendition of the item (1080x1080). May contain music.

**D6. Sparks (2017), AV1 10-bit encode, 1920x1080**

- Good for: DIFFICULT CASE, 10-bit in a modern codec: AV1 Main, yuv420p10le, 1080p, 9 minutes, no audio: 10-bit decoding, AV1 software decode speed on this PC, proxy creation.
- Local path: `test_media/golden/difficult/netflix_sparks_av1_10bit_1080p.mp4` (63 046 847 bytes)
- Downloaded from: <https://s3.amazonaws.com/download.opencontent.netflix.com/AV1/Sparks/Sparks-5994fps-AV1-10bit-1920x1080-2194kbps.mp4>
- Page: <https://opencontent.netflix.com/> (Netflix Open Content (AV1 encodes))
- Creator: Netflix
- Licence: CC BY-NC-ND 4.0 according to the license.txt beside the file (the site's general statement says CC BY 4.0; the stricter one is assumed here), <http://creativecommons.org/licenses/by-nc-nd/4.0/>
- Attribution (required): Sparks, copyright Netflix Inc., CC BY-NC-ND 4.0, https://opencontent.netflix.com/
- Language: none (no audio)
- SHA-256: `629f864e5f7b6d77b12e4d648394f429c9a43a1c1f6edbe6419af18010d578cb`
- Notes: Not tagged as HDR (no transfer characteristics in the stream). Non-commercial, no-derivatives terms: private test input only.

### 10. Open movies (Blender trailers; extra, not on the wanted list)

| Id | File | Length | Picture | Sound | Language | Licence | Size |
|---|---|---|---|---|---|---|---|
| O1 | `blender_big_buck_bunny_trailer_1080p.mov` | 0:33 | 1920x1080, 25 fps, h264 | aac, 6 ch | none | CC BY 3.0 | 29.4 MB |
| O2 | `blender_sintel_trailer_1080p.mp4` | 0:52 | 1920x1080, 24 fps, h264 | aac, 2 ch | en | CC BY 3.0 | 13.9 MB |

**O1. Big Buck Bunny, trailer (1080p)**

- Good for: Short animated trailer with music and titles: cinematic cuts, colour work, export checks on a QuickTime container.
- Local path: `test_media/golden/open_movies/blender_big_buck_bunny_trailer_1080p.mov` (30 874 052 bytes)
- Downloaded from: <https://download.blender.org/peach/trailer/trailer_1080p.mov>
- Page: <https://peach.blender.org/about/> (Blender Foundation (download.blender.org))
- Creator: Blender Foundation (Peach open movie project)
- Licence: CC BY 3.0, <https://creativecommons.org/licenses/by/3.0/>
- Attribution (required): (c) copyright 2008, Blender Foundation / www.bigbuckbunny.org
- Language: none (music and effects)
- SHA-256: `67a3abdfd142e6c32a1994960077a5669b59a5745adceac41de8de540736dc9f`

**O2. Sintel, trailer (1080p)**

- Good for: 52-second film trailer with dialogue over music: ducking, speech over a music bed, trailer-style pacing.
- Local path: `test_media/golden/open_movies/blender_sintel_trailer_1080p.mp4` (14 621 544 bytes)
- Downloaded from: <https://download.blender.org/durian/trailer/sintel_trailer-1080p.mp4>
- Page: <https://durian.blender.org/sharing/> (Blender Foundation (download.blender.org))
- Creator: Blender Foundation (Durian open movie project)
- Licence: CC BY 3.0, <https://creativecommons.org/licenses/by/3.0/>
- Attribution (required): © copyright Blender Foundation | durian.blender.org
- Language: en (a few lines of dialogue over music)
- SHA-256: `34bbd52a4b89fdf63c8ace50b268da26653a59508288100cd3c23de276db7931`

## 4. Licences: what each source says

Quotes are as read on 12 November 2026. Where a quote was returned by the session's page-reading tool and not seen
in the raw page, it is marked "(via the page reader)"; check the page itself before relying on the exact wording.

### NASA (9 files: T1-T3, C1, C2, V1, V2, D1, D5; D4 is also a NASA recording, taken from Wikimedia Commons)

Source: NASA media usage guidelines, <https://www.nasa.gov/nasa-brand-center/images-and-media/>.

- "NASA content – images, audio, video, and media files used in the rendition of 3-dimensional models, such as
  texture maps and polygon data in any format – generally are not subject to copyright in the United States."
- "NASA should be acknowledged as the source of the material."
- "NASA content used in a factual manner that does not imply endorsement may be used without needing explicit
  permission."
- "NASA occasionally uses copyright-protected material of third parties with permission on its website. [...]
  NASA's use does not convey any rights to others to use the same material."
- "If a NASA image, audio, video or media includes an identifiable person, using the media for commercial purposes
  may infringe that person's right of privacy or publicity, and permission should be obtained from the person."
- "The NASA Insignia, Logotype, identifiers, and imagery are not in the public domain."

What this means here: fine for tests. In public, credit NASA, do not suggest NASA endorses Cutroom, and take care
with faces, with the NASA logo, with the guest speaker and slides in T3, with the SpaceX suits in D1, and with
music inside finished NASA videos (C2, V1, V2, D5), which NASA may have licensed from someone else.

### Wikimedia Commons (14 files: Q1-Q7, S1, S2, B9, M1-M3, D4)

Each file has its own licence on its own page; there is no site-wide licence. English Wikipedia's reuse page
says "Each media file has its own licensing statement which must be verified" (via the page reader,
<https://en.wikipedia.org/wiki/Wikipedia:Reusing_Wikipedia_content>). The licence recorded for each file in
section 3 is the one on its file page:

- CC0 1.0 (Q1, Q5): "Creative Commons Zero, Public Domain Dedication". No conditions.
- CC BY-SA 4.0 (Q2, Q3, Q4, Q6, Q7), CC BY-SA 3.0 (S2), CC BY-SA 2.5 (B9): credit the author, link the licence,
  and license anything built from the file under the same terms.
- CC BY 3.0 (S1, M2, M3): credit the author and link the licence.
- Public domain (D4 as a NASA work; M1 because Musopen released the recording). M1's page quotes Musopen: "The
  music on this site is given a public domain license, therefore, there are technically no restrictions on what
  you do with it. We do ask, out of courtesy, two things. One, that you do not directly sell our recordings for
  profit [...] Two, we ask that any commercial or derived works attribute Musopen somewhere".

A licence tag on Commons is put there by the uploader. It is trustworthy when the uploader is the author, which
is the case for Q1-Q7, S1 and S2 ("Own work"). For M2 and M3 the page points to the artist's own CC BY statement
(incompetech.com; the performer's SoundCloud page). B9 came from Malayalam Wikipedia in 2010 with its author's
CC BY-SA 2.5 tag; that older transfer was not traced further.

### LibriVox, hosted on the Internet Archive (7 files: U1, U2, H1, H2, Q8, Q9, Q10)

Source: <https://librivox.org/pages/public-domain/> (via the page reader): "LibriVox recordings are in the public
domain", "This means anyone can use all our recordings however they wish (even to sell them)", and "all our
recordings are public domain in the USA, but not necessarily in other countries". Each item's record on
archive.org says "Librivox recording of a public-domain text" and carries a public-domain licence link; the
uploader is `info@librivox.org`.

What this means here: no conditions. The caution about other countries concerns the texts (Ghalib died in 1869,
Premchand in 1936, Pickthall in 1936, al-Mawardi in 1058), not the volunteers' recordings.

### Internet Archive, uploaded by the makers themselves (3 files: U3, U4, D3)

The Archive hosts files; it does not license them. Its terms (dated 31 December 2014; the live page needs
JavaScript, so the text was read in the Wayback Machine copy of 1 January 2024) say access "is granted for
scholarship and research purposes only" and that the Archive does not "guarantee or warrant that the content
available in the Collections is accurate, complete, noninfringing, or legally accessible in your jurisdiction".

So a licence mark on an Archive item is only as good as the person who set it. A search for Urdu video with a
"public domain" mark returned pirated films and extremist videos. U3, U4 and D3 were taken because the uploader is plainly
the maker: the descriptions of U3 and U4 say "By: maqsood hasni" and name him as the voice, and the uploader's
address is his; D3 is a phone clip uploaded by `maiki@interi.org` with creator "maiki". U3 and U4 are CC BY-ND
3.0 (credit, no edited versions shared); D3 is CC0.

### Blender Foundation (2 files: O1, O2)

Sources (via the page reader): <https://peach.blender.org/about/> and <https://durian.blender.org/sharing/>.

- Big Buck Bunny: "The results of the Peach open movie project has been licensed under the Creative Commons
  Attribution 3.0 license." "In short, this means you can freely reuse and distribute this content, also
  commercially, for as long you provide a proper attribution." The credit asked for when parts are reused:
  "(c) copyright 2008, Blender Foundation / www.bigbuckbunny.org".
- Sintel: "The results of the Durian Open Movie project are being licensed under the Creative Commons Attribution
  3.0 license." The credit: "© copyright Blender Foundation | durian.blender.org".
- Both pages exclude the logos on the sites from the licence.

### Netflix Open Content (2 files: D2, D6)

Source: <https://opencontent.netflix.com/> and the licence files in the download bucket.

- The site and the file `SolLevante/creative-commons-attribution-4-intl-public-license.txt` say: "Our open source
  content is available under the Creative Commons Attribution 4.0 International Public License." D2 is recorded
  under that.
- The AV1 folder is different. `AV1/Sparks/license.txt` (October 2019) says: "This video sequence is licensed
  under the Creative Commons Attribution-NonCommercial-NoDerivatives 4.0 International License." The same folder
  now also holds the CC BY 4.0 text. The two statements disagree, so D6 is recorded under the stricter one:
  private, non-commercial test input, never shared in an edited form.

### Mixkit (8 files: B1-B6, V3, V4)

Source: <https://mixkit.co/license/> (the "Stock Video Free License" text that the page loads) and the user terms
at <https://mixkit.co/terms/>.

- "Items under the Mixkit Stock Video Free License can be used in your commercial and non-commercial projects,
  for free."
- "You're permitted to download, copy, modify, distribute, publicly perform and broadcast the Items. [...]
  Attribution is not required, however, we would appreciate it if you credit Mixkit where reasonably possible."
- "There are some important limits to these rights, described in our User Terms." Those terms say you must not
  "rent, license, sublicense, sell, resell or otherwise commercially exploit or make Mixkit or any Item available
  to any third party [...] including aggregate or collate an Item(s) and make available on a stock or inventory
  basis", and must not "use scripts or bots to mass download Items".

All eight clips showed "Mixkit Stock Video Free License" on their own pages. Many other Mixkit clips, among them
most of the mosque footage, now carry the "Stock Video Restricted License" ("can be used in personal projects
only", 720p); none of those was taken. The Mixkit terms also bring in Envato's Acceptable Use Policy and Fair Use
Policy. Those two pages refused automated reading (HTTP 403) and were **not read**; the owner should read them
before any public use of a Mixkit clip.

### Coverr (2 files: B7, B8)

Source: <https://coverr.co/license>, "Last updated November 4, 2026".

- Allowed: "Any project. Commercial or personal, at no cost."
- Not allowed: "Selling the files as they are. No selling, giving away or uploading the raw files, packs or
  collections to other stock sites or marketplaces." and "Bulk downloading the library, including to build
  datasets."
- "Nothing from Coverr may be used to train, fine-tune, distill or evaluate AI models, or go into a dataset for
  that purpose."
- "Attribution [...] Not required for anything you download from Coverr, on any plan, though it's always
  appreciated."

Coverr now also publishes AI-generated clips. B7 and B8 were uploaded in 2019 and are not marked "AI generated".

### Sources whose licences were read and that were not used

- **Pexels** (<https://www.pexels.com/license/>, via the page reader): "All photos and videos on Pexels are free
  to use." "Attribution is not required." "Don't redistribute or sell the photos and videos on other stock photo
  or wallpaper platforms." Not used: the site and its video host answer automated clients with a Cloudflare
  challenge (HTTP 403), and its robots.txt disallows `*/download/*`.
- **Pixabay** (<https://pixabay.com/service/license-summary/>, via the page reader): "You cannot sell or
  distribute Content (either in digital or physical form) on a Standalone basis." Not used: the same Cloudflare
  challenge (HTTP 403).
- **Tears of Steel** (<https://mango.blender.org/sharing/>, via the page reader): "The proceedings and results of
  the Mango Open Movie project are being licensed under the Creative Commons Attribution 3.0", credit "(CC)
  Blender Foundation | mango.blender.org". Its soundtrack files are separate: the `copyright.txt` beside them
  says "Creative Commons Attribution-NoDerivs 3.0". Not downloaded (355 MB).
- **Codec Calamity benchmark videos** (<https://codecalamity.com/projects/benchmark-videos>, via the page reader):
  "They are licensed under CC BY-ND 4.0 Deed". Not downloaded (the HDR clips are 479 MB and more).

## 5. Credit lines for anything shown in public

Nothing here needs a credit while it stays a private test input. If a frame or a second of any file below is ever
shown or shared outside this PC (a demo video, a screenshot in the README, a bug report), these lines are licence
conditions, not courtesies:

- T1 `nasa_60_seconds_janet_lane_1080p.mp4`: Credit: NASA / Glenn Research Center
- T2 `nasa_behnken_demo2_mission_720p.mp4`: Credit: NASA / Johnson Space Center
- T3 `nasa_goddard_colloquium_lecture_macdonald_720p_vfr.mp4`: Credit: NASA's Goddard Space Flight Center
- C1 `nasa_ksc_beutel_interviews_dutton_450p.mp4`: Credit: NASA / Kennedy Space Center
- C2 `nasa_podcast_small_steps_186_supercomputing.mp3`: Credit: NASA (Small Steps, Giant Leaps podcast)
- U3 `ia_maqsood_hasni_sawal_ka_jawab_urdu.mp3`: "Sawal Ka Jawab" by Maqsood Hasni, CC BY-ND 3.0, https://archive.org/details/SawalKaJawab (no-derivatives: an edited version may not be shared at all)
- U4 `ia_maqsood_hasni_taleem_aur_roti_urdu.mp3`: "Taleem Aur Roti" by Maqsood Hasni, CC BY-ND 3.0, https://archive.org/details/TaleemAurRotionlineAudioConverter.com (no-derivatives: an edited version may not be shared at all)
- Q2 `commons_al_fatiha_mujawwad_aaqib_azeez.mp3`: Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- Q3 `commons_al_zalzalah_murattal_aaqib_azeez.mp3`: Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- Q4 `commons_al_qamar_mujawwad_aaqib_azeez.mp3`: Recitation by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- Q6 `commons_adhan_aaqib_azeez.mp3`: Adhan by Aaqib Azeez (Atcovi), CC BY-SA 4.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- Q7 `commons_adhan_in_shalqar_mosque_720p.webm`: Video by Esetok, CC BY-SA 4.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- B9 `commons_hajj_tawaf_2007_352p.ogv`: Video by Bluemangoa2z, CC BY-SA 2.5, via Wikimedia Commons (share-alike: the result must carry the same licence)
- V1 `nasa_artemis2_avatar_vertical_608x1080.mp4`: Credit: NASA
- V2 `nasa_eus_dome_progress_vertical_608x1080.mp4`: Credit: NASA / Sam Lott and Brandon Hancock
- S1 `commons_how_to_make_a_wikilink_1440p.webm`: Screencast by Psypherium, CC BY 3.0, via Wikimedia Commons
- S2 `commons_citing_sources_tutorial_part1_600p.ogv`: Tutorial by Sage Ross, CC BY-SA 3.0, via Wikimedia Commons (share-alike: the result must carry the same licence)
- M2 `commons_kevin_macleod_monkeys_spinning_monkeys.ogg`: "Monkeys Spinning Monkeys" Kevin MacLeod (incompetech.com), licensed under Creative Commons: By Attribution 3.0, http://creativecommons.org/licenses/by/3.0/
- M3 `commons_goedhart_debussy_clair_de_lune_piano.ogg`: "Clair de lune" (Debussy) performed by Laurens Goedhart, CC BY 3.0, via Wikimedia Commons
- D1 `nasa_demo2_walkout_4k_5994fps.mp4`: Credit: NASA / Kennedy Space Center
- D2 `netflix_sol_levante_leaves_prores4444_12bit.mov`: Sol Levante (2020) by Netflix and Production I.G, CC BY 4.0, https://opencontent.netflix.com/
- D5 `nasa_minute_2026-03-13_square_1080.mp4`: Credit: NASA
- D6 `netflix_sparks_av1_10bit_1080p.mp4`: Sparks, copyright Netflix Inc., CC BY-NC-ND 4.0, https://opencontent.netflix.com/ (no-derivatives: an edited version may not be shared at all)
- O1 `blender_big_buck_bunny_trailer_1080p.mov`: (c) copyright 2008, Blender Foundation / www.bigbuckbunny.org
- O2 `blender_sintel_trailer_1080p.mp4`: © copyright Blender Foundation | durian.blender.org

Credit is asked for but not required for the Mixkit and Coverr clips and for the Musopen recording (M1). The CC0,
LibriVox and Apollo 13 (D4) files need none.

## 6. How the collecting was done

**Tools and pace.** Windows curl and ffprobe 9.0.2, driven by small scripts kept outside the repository. One
download at a time. At least 5 seconds between downloads, 12 seconds for the Mixkit and Coverr file hosts, 75
seconds for `upload.wikimedia.org`. The client name sent was `CutroomGoldenMediaCollector/1.0 (offline test-media
collection; one request at a time)`; no personal details were sent anywhere. No account, API key, login, cookie or
paywall was used.

**Checks on each file.** After each download ffprobe had to open the file and report a duration and at least one
audio or video stream, or the file would have been deleted. All 47 downloads passed; nothing was deleted. SHA-256
was computed over the whole file. Nothing was transcoded. On fourteen files two light measurements were made with
ffprobe alone, at low priority: silences (lavfi `silencedetect`, quieter than -45 dB for 2 seconds or more) and the
gaps between video frames (packet timestamps, no decoding). The slowest took 18 seconds. Nobody watched or listened
to any file, so what a file shows or says is taken from its page and its caption file.

**Site by site.**

| Site | What its robots.txt and terms say | What was done |
|---|---|---|
| `images-api.nasa.gov`, `images-assets.nasa.gov`, `www.nasa.gov` | `www.nasa.gov`: `User-agent: * Allow: /`. The search API host has no robots.txt (404); the asset host is a storage bucket | About fifteen searches and twenty item look-ups through NASA's public library API; 9 files and 6 caption files. C2's audio is served by `traffic.megaphone.fm`, the address in NASA's own podcast feed |
| `archive.org` | robots.txt disallows only `/control/` and `/report/` | Its search and metadata interfaces; 10 files |
| `upload.wikimedia.org`, `en.wikipedia.org` | `upload`: disallows only `/wikipedia/commons/archive/`. `en.wikipedia.org`: disallows `/w/` and `/api/` for all agents | Only `/wiki/` pages were read. The MediaWiki API, Special:Search and the Wikidata query service (robots.txt: `Disallow: /sparql`) were not used. 14 files |
| `download.blender.org` | `User-agent: * Allow: /`, and a list of AI-training crawlers disallowed by name (note 2 below) | Eight folder listings and one text file read; 2 files |
| `librivox.org` | The same managed robots.txt as Blender | One page read (the public-domain statement). The recordings came from `archive.org` |
| Netflix Open Content bucket | A public bucket that the site's own download page browses. Its dotted host name fails the TLS name check, so the path-style address `s3.amazonaws.com/download.opencontent.netflix.com/` was used, with certificate checking left on | Folder listings; 2 files |
| `mixkit.co`, `assets.mixkit.co` | robots.txt: `Allow: /`. Terms: no "scripts or bots to mass download Items" | 6 listing pages, 12 item pages, the licence and terms pages; 8 files, each through the download dialog of its own page |
| `coverr.co`, `cdn.coverr.co` | robots.txt: `Allow: /`, `Disallow: *?q=*` | The search address was not used. 1 tag page, 2 item pages; 2 files |
| `pexels.com`, `videos.pexels.com` | robots.txt disallows `*/download/*` and search queries; both hosts answer automated clients with a Cloudflare challenge (HTTP 403) | Licence read. **Blocked, skipped** |
| `pixabay.com` | Cloudflare challenge (HTTP 403) on the video listing | Licence read. **Blocked, skipped** |
| `opengameart.org` | robots.txt names `Claude-Code` (this tool) under `Disallow: /` | **Not used at all**; only robots.txt was read |
| `freepd.com` | The front page says the site is permanently closed | Nothing |
| `incompetech.com` | Licence page read ("Requires that you credit the music") | Nothing downloaded there; M2 came from Commons |
| `videvo.net` | robots.txt fetched | Not examined further |

**Three things the owner may want to look at.**

1. **`commons.wikimedia.org` does not resolve on this PC.** The router's DNS answered "Query refused" for that one
   name all session, while `en.wikipedia.org` and `upload.wikimedia.org` resolved normally. The DNS settings were
   not changed and no address was forced. File pages were read at `en.wikipedia.org/wiki/File:<name>`, which shows
   the Commons description page (author, source, licence, file history), and the files came from
   `upload.wikimedia.org`. One attempt to read a Commons category through a third-party mirror was stopped by the
   session's safety check and was not tried again. The "Page" links in section 3 are the proper
   `commons.wikimedia.org` addresses; they were not opened from this PC and may not open in the owner's browser
   either. Because Commons' own search and categories were out of reach, Commons files were found only through
   Wikipedia articles that embed them. That search was narrow: there is certainly more usable footage on Commons
   (mosques, cities, people at work) than was found.
2. **Two sites name Anthropic's crawlers in robots.txt.** `download.blender.org` and `librivox.org` publish the
   same managed file: every agent is allowed (`User-agent: *`, `Allow: /`, with `Content-Signal:
   search=yes,ai-train=no,use=reference`), and a list headed "Training crawlers" is disallowed, among them
   `ClaudeBot`, `anthropic-ai` and `Claude-Web`. This collection was done by Claude Code at the owner's request. It
   was not crawling, and nothing was collected for AI training, so the general rule was taken to apply: two
   trailers were downloaded from `download.blender.org` and one page was read on `librivox.org`. If the owner
   reads those rules more strictly, O1 and O2 are the files to delete; both trailers are easy to fetch by hand.
3. **Wikimedia answered "too many requests" once.** Three header requests two seconds apart (to compare the sizes
   of the smaller renditions of Q5) brought HTTP 429 on the third. From then on every request to
   `upload.wikimedia.org` waited at least 75 seconds after the one before, and no further 429 came. Wikimedia asks
   automated clients to put contact details in the client name; none were sent, because the owner's details are
   not given to outside services without being asked.

Two smaller notes. Eight Mixkit clips in one session is not "mass download" in any ordinary reading, but if the
owner disagrees the files are B1-B6, V3 and V4. And Q5 is Wikimedia's own 720p rendition of a 1080p upload:
Wikimedia can regenerate renditions, so a fresh download may not match the recorded SHA-256. The original is at
<https://upload.wikimedia.org/wikipedia/commons/3/39/Live_recitation_of_Surah_Yusuf%2C_verses_1_-_22_in_Hafs_an_Asim.webm>
(248 MB).

## 7. Wanted and still missing

| Wanted | State | What was found |
|---|---|---|
| Bayan (Islamic lecture) with a licence that permits reuse | **Empty** | See below |
| Nasheed-like audio without instruments, CC0 or CC BY | **Empty** | Wikipedia's Nasheed, Hamd and Islamic music articles embed no audio, and no source offering a nasheed under an open licence from its rights holder turned up. The search was short. The owner's route in X13 (own folders, approved sources, the YouTube Audio Library) is the right one |
| A true HDR clip (PQ or HLG) | **Empty** | Licensed HDR clips exist but are too large for the 1.5 GB limit: Codec Calamity's "Butterfly (HDR)" (2160p HEVC 10-bit HDR10, 1 min 24 s, 479 MB, CC BY-ND 4.0) and "Christmas Surprise" (30 s, 774 MB); Netflix's HDR masters of Meridian, Sparks and Sol Levante (many gigabytes, CC BY 4.0). Ten seconds from the owner's own phone would be the simplest true-HDR input |
| A variable-frame-rate phone clip | **Partly** | D3 is a real phone clip but only 320x240. T3 is 720p and strongly variable, but it is a meeting recording, not a phone |
| Urdu or Hindi speech on video | **Empty** | The Urdu and Hindi files are audio only |
| A podcast with two people on camera | **Partly** | C1 is a two-person interview of 2.5 minutes at 800x450. NASA's video podcasts are long: even at 640x360 they are 114 MB (Rocket Ranch 8, 51 minutes) and 190 MB (Gravity Assist, 17 minutes) |
| Mozilla Common Voice clips in Urdu and Hindi | **Not attempted** | Common Voice is distributed as whole datasets; whether single clips can be had without the dataset form was not checked today |
| Pexels and Pixabay footage | **Blocked** | Both sites answer automated clients with a Cloudflare challenge. The owner can download from them by hand in a browser; their licences are quoted in section 4 |

**Bayan in detail.** Three things were looked at, and none was downloaded.

1. *Bayan ul Quran by Dr Israr Ahmed on archive.org* (items `bayanulquran1998` and `Bayan-ul-Quran`). Both carry
   a CC BY-NC-SA 3.0 mark and were uploaded by an uploader account linked to quranacademy.com; the lectures are
   1280x720 originals of 490 to 600 MB each. Quran Academy is the publisher's own institution, so the mark may well
   be genuine. But the publisher's site (`quranacademy.edu.pk`, Anjuman Khuddam ul Quran) says in its terms "All
   rights reserved" and shows no Creative Commons statement, and a web search found a podcast listing of the
   series marked "Copyright© Dr. Israr Ahmed". The licence could not be tied to the rights holder with certainty,
   so nothing was taken. One email to Anjuman Khuddam ul Quran would settle it. Note also that NC means
   non-commercial.
2. *Other Urdu Bayan uploads on archive.org.* A search found some 450 items with a "Public Domain Mark" or a
   Creative Commons label, almost all set by third parties (fan sites, blogs, individual collectors). A recent
   lecture does not become public domain because an uploader chose that label. None was taken.
3. *Wikipedia's Khutbah, Friday prayer and Tafsir articles* embed no lecture recording.

The golden Bayan project therefore waits for the owner's own recordings (item 63 c in `OWNER_REQUESTS.md`).

## 8. Looked at and not taken

Everything here was seen during the search and left on its site. "Verified" means the licence was read on the page
named; "not checked" means only the title was seen.

| What | Where | Licence as read | Why it was not taken |
|---|---|---|---|
| Tears of Steel, 720p film (12 min, live action with dialogue) and its English subtitles `TOS-en.srt` | <https://download.blender.org/demo/movies/ToS/tears_of_steel_720p.mov> (355 MB); subtitles in `/demo/movies/ToS/subtitles/` | CC BY 3.0, credit "(CC) Blender Foundation | mango.blender.org" (verified) | Size. The best next addition if room is made: dialogue with ready subtitles. |
| Big Buck Bunny in 4K at 60 fps | <https://download.blender.org/demo/movies/BBB/> (`bbb_sunflower_2160p_60fps_normal.mp4.zip`, 641 MB) | CC BY 3.0 (verified for the film) | Size. |
| The 1080p original of Q5 (live recitation of Surah Yusuf) | <https://upload.wikimedia.org/wikipedia/commons/3/39/Live_recitation_of_Surah_Yusuf%2C_verses_1_-_22_in_Hafs_an_Asim.webm> (248 MB) | CC0 1.0 (verified) | Size; Wikimedia's 720p rendition was taken instead. |
| More recitations by the same reciter (Aaqib Azeez): Ya-Sin, Ar-Rahman, Al-Mulk, Al-Kahf, Al-Baqarah, Al-Ikhlas, Al-Kawthar | Wikimedia Commons, files named "Chapter N, Name (Murattal or Mujawwad) - Recitation of the Holy Qur'an.mp3"; embedded in the English Wikipedia articles on those surahs | Al-Kawthar (Mujawwad): CC BY-SA 4.0 (verified). The others: not checked | Five recitation files were enough for a first set. |
| Recitations by famous reciters: "Ayatul Kursi by AbdurRahman Al Sudais.wav", "112.AlIkhlas-MisharyRashedAlafasy.ogg" | Wikimedia Commons; embedded in the Throne Verse and Al-Ikhlas articles | Not checked | A licence tag on a famous reciter's recording needs proof that the rights holder released it. Their pages were not opened. |
| Eid al-Fitr Fajr azan at Malmo Mosque, 19 August 2012 (video, 4 min, 720p) | Wikimedia Commons, `File:Eid al-Fitr Fajr azan at Malmö Mosque - 19 August 2012.webm` (74.75 MB) | CC BY 3.0, imported from the Islamic Center Malmo's YouTube channel with a Commons licence review (verified) | One adhan video (Q7) was enough. |
| Bayan ul Quran by Dr Israr Ahmed (Urdu Quran lectures, 1998) | <https://archive.org/details/bayanulquran1998> and <https://archive.org/details/Bayan-ul-Quran> | CC BY-NC-SA 3.0 as marked by an uploader account linked to quranacademy.com; the publisher's site says all rights reserved | The licence could not be tied to the rights holder with certainty (section 7). |
| Other Urdu Bayan uploads (Tariq Jameel, Zulfiqar Ahmed, Taqi Usmani, Farhat Hashmi and many more) | archive.org, about 450 items | "Public Domain Mark" or CC labels set by third-party uploaders | The uploaders are not the rights holders. |
| HDR clips: "Butterfly (HDR)" 2160p HEVC 10-bit HDR10 (479 MB), "Christmas Surprise" HDR10 (774 MB) | <https://codecalamity.com/projects/benchmark-videos> (Dropbox links) | CC BY-ND 4.0, credit "CDGriffith Photography" (verified, via the page reader) | Size. |
| Netflix HDR masters (Meridian, Sparks, Sol Levante, Cosmos Laundromat) | <https://opencontent.netflix.com/> | CC BY 4.0 per the site (verified) | Many gigabytes each. |
| President Kennedy's speech at Rice University, 12 September 1962 (18 min, 640x480) | Wikimedia Commons, `File:President Kennedy's Speech at Rice University.ogv` (228 MB) | Public domain (verified) | Size; T3 covers the long lecture. |
| Hubble Maps Jupiter in 4k Ultra HD (1 min, 3840x2160, VP8) | Wikimedia Commons, `File:Hubble Maps Jupiter in 4k Ultra HD.webm` (217 MB) | Public domain, NASA (verified) | Size; D1 and B3 cover 4K. |
| The 2160x3840 original of V2 (a 4K vertical clip) | The same NASA library item as V2, `~orig.mp4` (219 MB) | NASA media | Size. |
| NASA podcasts on video: Rocket Ranch 8 (51 min), Gravity Assist: Looking For Life in Ancient Lakes (17 min), Houston We Have a Podcast: Artemis Flight Directors | <https://images.nasa.gov/> (search "podcast") | NASA media | Size: 114 MB and 190 MB even at 640x360; the third is 607 MB at 640x360. |
| Mosque clips under Mixkit's Restricted licence: drone flying above a mosque (11922), inside a mosque in Istanbul (15694), man reading the Quran inside a mosque (34208), person reading the Quran inside a mosque (34275) | <https://mixkit.co/free-stock-video/mosque/> | Mixkit Stock Video Restricted License: "can be used in personal projects only", 720p (verified) | Free-licence clips were preferred. These would be allowed for private tests if more mosque footage is wanted. |
| Other Coverr mosque clips: Kayseri in Turkey, Mosque at night, A mosque at night, St John's Wood mosque | <https://coverr.co/stock-video-footage/mosque> | Coverr licence | Two were enough. |
| Narendra Modi's address of 19 March 2020 (Hindi, 29 min, audio) | Wikimedia Commons, `File:Narendra Modi voice.ogg` (15.7 MB) | CC BY 3.0 (verified) | A head of government's address is a poor neutral test input; the LibriVox Hindi files cover the language. |
| Urdu story "Sundar Ban Ki Akhari Sair" (39 min, audio) | <https://archive.org/details/SundarBanKiAkhariSairBySofiaNaz> | CC0 as marked by the uploader, a magazine site | It is not clear that the uploader holds the rights in the reading. |
| Urdu classroom story session "Bi Chiria Ki Khani" (14 min, audio, noisy) | <https://archive.org/details/BiChiriaKiKhani> | CC BY-ND 4.0 as marked by the uploader | Children's voices in a school recording. |
| Apollo 11 landing film with radio sound (4.5 min, 320x240) and Neil Armstrong's first words (8 s) | Wikimedia Commons, `File:AP11 FINAL APPROACH.ogv`, `File:Phrase de Neil Armstrong.oga` | Public domain (verified) | D4 covers the noisy radio recording. |
| Pexels and Pixabay videos | <https://www.pexels.com/>, <https://pixabay.com/> | Their own licences (section 4) | Both block automated clients (Cloudflare challenge, HTTP 403). |
| CC0 music from OpenGameArt | <https://opengameart.org/> | Per item | Its robots.txt disallows Claude Code by name; the site was not used. |
| Public-domain music from FreePD | <https://freepd.com/> | Public domain, as the site described it | The front page says the site is permanently closed. |

## 9. Checking or fetching the files again

`tests/golden_media.json` has, for every file, the local path, the download address, the size in bytes and the
SHA-256. To check one file in PowerShell:

```
Get-FileHash -Algorithm SHA256 test_media\golden\talking_head\nasa_60_seconds_janet_lane_1080p.mp4
```

The result must equal the `sha256` recorded for that file. If the folder is ever lost, each file can be fetched
again from its `url`. Two cautions: Q5 is a rendition that Wikimedia may regenerate (section 6), and the Mixkit and
Coverr addresses are the sites' current file addresses and may change.

A golden project should refuse to run, with a plain message, when a media file is missing or its SHA-256 differs.
The media is not in git, so a fresh clone has none of it.

## 10. Which files suit which golden project

The owner's list (Q13) names the kinds of project. This is a starting suggestion for whoever builds them, not a
decision.

| Golden project | Files |
|---|---|
| Talking head | T1 (one minute, 1080p, captions), T2 (five minutes, pauses, "uh"s, long silences at both ends) |
| Podcast | C2 (17 minutes, audio), C1 (two people, named speakers in the captions) |
| Bayan | **None yet.** Until the owner's recordings arrive: T3 for length and structure only |
| Quran and Islamic | Q5 (recitation on video), Q1-Q4 (recitation), Q8 and Q9 (the English translation of the same surahs), Q6 and Q7 (adhan), B1, B2, B7, B8, B9 (mosque b-roll) |
| Shorts | V1-V4, D5 (square to vertical), T1 (landscape talking head to vertical) |
| Documentary | Narration from C2 or T3 over B1-B9, with O1 and O2 for film-style cuts |
| Captions | Urdu: U1-U4. Hindi: H1, H2. English with reference captions: T1, T2, T3, C1, V1, D5 |
| Audio | D4 (noise), M1-M3 under T1 or T2 (ducking), O1 (5.1 sound), T2 and V2 (long silences) |
| Motion graphics | S1 and S2 (callouts and zooms on a screen recording), B8 (a locked-off shot for titles) |
| Complex timelines | D1 (4K, 59.94 fps), B3 (4K), D2 (12-bit, alpha), D6 (10-bit AV1), D3 and T3 (variable frame rate), mixed frame rates from B1-B9 |

## 11. The golden projects (built on 12 November 2026)

Nine short projects are now made by code from these files (`golden_real.py`). They are saved in the golden
folder, `C:\Users\<you>\Cutroom-Golden\projects\`, outside the repository and never in git. Each project has a
record next to it, `real-<name>.golden.json`: every file it uses, with its SHA-256, licence and credit line.

    python golden_projects.py real                  build the projects that are not there yet
    python golden_projects.py real --rebuild NAME   build one again (then it must be approved again)
    python golden_projects.py check                 export each project, compare with its approved render
    python golden_projects.py approve NAME          accept the latest render (only this ever sets the expected one)

How it stays honest (rule 28 and section 9):

- Before a project is built, each file is checked against its SHA-256 in `tests/golden_media.json`. A missing or
  changed file skips that project with the reason. Nothing is put in its place.
- Before each render, the check reads the record and checks the files again. A project with a changed file is
  skipped, its last render is removed (so it cannot be approved by mistake), and the report says why.
- The first run has no approved render: the report says "No approved render yet" for each project. Only the owner's
  `approve` command makes a render the expected one. Later runs list only what differs.

The owner's rules, checked when a project is built and again at every check:

- No ordinary music in an Islamic project. The `music/` files are refused there (`golden_real.rule_problems`).
- Quran recitation only in an Islamic project. Every recitation file is a protected source range over its whole
  length, so no automatic cut can take part of it.
- No verse captions: there is no verified verse text for these files yet (X3), so none are made.

| Project | What it tests | Files | Length |
|---|---|---|---|
| `real-talking-head-captions` | One speaker, 1080p, captions from NASA's own caption file, a light grade | T1 | 6 s |
| `real-conversation-two-tracks` | Two people (800x450, 23.976 fps timeline), sound unlinked to its own track, a second voice track (noisy radio) as a J-cut, title card | C1, D4 | 7 s |
| `real-quran-recitation-protected` | Islamic: recitation on video, then recitation over mosque b-roll; both protected; no music | Q5, Q3, B2 | 7 s |
| `real-vertical-short` | 1080x1920 Short, word-pop captions from the clip's SRT, a dissolve | V1, V3 | 7 s |
| `real-documentary-broll-titles` | Interview under 4K and 720p b-roll with a dissolve, a lower third, a credit line | T2, B3, B6 | 6 s |
| `real-music-ducking` | Not Islamic: Hindi speech with instrumental music ducked under it, fades | B4, H2, M2 | 6 s |
| `real-motion-graphics` | Noise, particles, a keyframed picture-in-picture, a typewriter title with a gradient | O1 | 5 s |
| `real-difficult-files` | 4K 59.94 fps, variable frame rate (lecture and phone), 10-bit AV1 with 12-bit ProRes 4444 above it (almost all transparent: the AV1 shows only while the alpha is honoured) | D1, T3, D3, D6, D2 | 7 s |
| `real-complex-timeline` | Dissolve, double speed, half speed with blended frames, a fade, picture-in-picture, music, markers | O2, S1, B5, V4, M3 | 6 s |

Measured on this laptop (12 November 2026, nothing else running): building all nine takes about 7 s (most of
it the SHA-256 of about 1 GB of media); `check` exports all nine in about 3 to 4.5 minutes (183 s and 261 s on two
runs). The slowest are the motion graphics (about 70 s: the keyframed picture-in-picture still takes the slow
per-pixel path, item 83) and the complex timeline (21-75 s). No render is approved yet: that is the owner's step.

The first check found that every title and caption was drawn as empty boxes: Qt's windowless (offscreen) platform
had no fonts. `golden_projects.py` now points it at the Windows font folder before it starts.

Two files the plan in section 10 suggested could not be used, and the app needs a fix for each:

- **C2 (the podcast MP3)** carries cover art. The app reads that picture as a 90 000 fps video stream and refuses
  the file ("Invalid source frame rate"). The conversation project uses D4 as its second voice instead.
- **S2 and B9 (`.ogv`, Theora)**: the app does not import `.ogv` files ("Unsupported media file type"). The complex
  timeline uses V4 for its picture-in-picture instead.

NASA's caption files (T1, C1) also do not open with the app's own caption import (cue settings such as
`A:middle` after the times, an empty first cue). The projects read them with their own small reader
(`golden_real.read_cues`).
