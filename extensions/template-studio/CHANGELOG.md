# Changelog: AI Template Studio (extension)

## 0.2.1 (2026-11-14)

- Works with Cutroom 0.7: it accepts Cutroom 0.5 up to (not including) 1.0, like Asset Hub and Publishing. 0.2.0 refused to install on Cutroom 0.7.0.

## 0.2.0 (2026-11-14)

- A self-check of a template before approval: safe area, text size, contrast, overlaps, empty text and missing fonts; it never blocks approval (face checks need vision and are not done).

## 0.1.0 (2026-11-06)

First release, built against Extension API v2 and template format v2 (order of work step 11).

- Generate a template from a description with any connected model: the format specification, two examples, the
  sequence's aspect and the Brand Kit's roles in the prompt; the answer held to a JSON schema; every validation
  problem sent back for up to three correction rounds.
- Copy Prompt for free chatbots and Upload Answer for the .json file they produce.
- Save Selection as Template with parameters declared for texts, colours, fonts, images and the duration.
- The approval loop: preview with Cutroom's own renderer, feedback in words (Refine), name and use_when editable,
  Approve and Save, optional insert into the sequence.
- Template Studio's own model choice next to Auto Edit's, on the app's providers and stored keys.
- The Self-Test's install check (`self_check`): generates from the built-in example, saves, reads back, deletes.
- Package build (`build_template_studio.py`): the zip for Manage Extensions and the Inno Setup installer.
- Deferred by the owner (request 72): Lottie / After Effects / Premiere Pro template import, a future update.
- Phase B slot for a vision model reviewing the preview: present, a no-op.
