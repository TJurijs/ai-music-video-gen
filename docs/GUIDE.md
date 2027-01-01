# Make a first cut

[Music Video Studio](../README.md) · [Models](MODEL_CATALOG.md) · [Publishing](PUBLISHING.md) · [Local data](LOCAL_DATA.md)

Try two shots before rendering the whole song. For example, start with a
pianist’s hands during the intro, then cut to the singer on the first word.
Listen across the cut. If the singer comes in late, you can adjust just that
shot and compare the two takes.

## 1. Song

Open **Connections** and add [OpenRouter](https://openrouter.ai/keys) for
lyrics, scene planning, stills and standard video generation. Connect
[fal](https://fal.ai/dashboard/keys) if you want timed words or a model that
uses the recorded performance. See [connection settings](LOCAL_DATA.md#connections)
for other options.

Select **New project**, give it a name and choose the aspect ratio. A
short visual style such as “warm stage lighting, dark wood, handheld close-ups”
can help tie shots together. **AI Expand** sends a separate planning request.

In **Song**, add the title and artist if you have them. Choose **Upload audio**
for MP3, WAV, M4A, AAC, OGG or FLAC. Upload starts analysis automatically.
Studio detects beats and sections locally, sends the audio to fal when
configured or OpenRouter otherwise, and can send lyrics to the selected
assistant for theme analysis. These requests may incur charges.

| If you need | Choose |
| --- | --- |
| Lyrics without timed words | OpenRouter transcription when fal is disconnected |
| Word timestamps and estimated voice changes | Scribe v2 via fal |
| Help hearing vocals in a dense mix | Isolate vocals + Scribe v2 via fal |
| Word timestamps without voice labels | Whisper via fal |

Use **Word timing** to listen from a specific word. **Edit lyrics** saves
corrections locally. Split timings marked ≈ are estimates. **Detect vocals
again** requests fresh timings without moving cuts or generating video.

### Optional songwriting with Suno

1. Open **Create song** on Projects or in the Song step. Connect your
   [Suno account](https://help.suno.com/en/articles/14486145) in the browser.
2. Choose **My lyrics**, **Song idea** or **Instrumental**. Add section labels,
   vocals and style. Tempo, key and length are directions to the model.
3. **Save version** keeps lyrics and settings in Studio without spending
   credits. **History** lets you reuse all or part of a version. Your unsaved
   draft stays in this browser. [Assistant tools](STUDIO_TOOLS.md) can read
   and edit saved versions.
4. To organize takes, choose **Enable workspaces** and **Set up workspaces**.
   New takes go to **Studio Drafts**. **Keep** moves a take to **Studio Keepers**.
   Both still appear in All Songs. Uncheck **Studio Drafts** to skip this setup.
5. Confirm **Generate two takes** to spend Suno credits. If interrupted,
   check Suno before starting again. **Review retry** reuses the request ID.
6. Choose **Listen on Suno**, download your pick and upload it in the Song
   step of an empty project. Download limits may apply.

## 2. Scene plan

Choose a **Video model**, **Video inputs** and **Resolution** before splitting
the song. The selected model determines which lengths and inputs are available.
Use adaptive timing for musical phrases or fixed lengths for predictable cuts.
You can also add a scene manually.

Select a scene to edit its timing, action and prompts. For a different cut,
make a new plan version. Projects opens the newest plan by default. Use the
version menu to revisit an older one.

## 3. Characters

For recurring performers, add a portrait or choose **Suggest from scene plan**.
Use consistent names in descriptions and prompts. Check the selected portraits
before rendering. An explicitly attached image stays pinned even if you
change the character’s active portrait later. Skip this step for a video
without recurring characters.

## 4. Generate

![Two-shot camera test in Generate with a singer as the first frame and a piano as the last frame](images/scene-settings.jpg)

*Example settings for a camera move from the singer to the keys. The amounts
shown are illustrative.*

Use **Settings & inputs** to override a single scene’s model, length or quality.
**Defaults** applies to the current plan version. Saving keeps individual
overrides. Applying defaults to all scenes requires confirmation.

| Creative goal | What to set |
| --- | --- |
| Start with a particular composition | Choose or generate a first frame. |
| Continue a moving shot | Link the previous clip’s last frame. Render the source clip first. |
| Land on a closing image | Pick a last frame if the selected mode supports it. |
| Keep a recurring person or place | Use **Add image** and specify whether the reference guides the still, video or both. |
| Match visible singing | Pick an audio-driven model, check the song excerpt and test one phrase. Lip sync can vary. |

Check the [model guide](MODEL_CATALOG.md) for combinations. A reference image
guides the look and may change framing. Review the estimate and inputs before
confirming a render. If interrupted, check **Resume video** before requesting
another take.

Open a clip and enable **Autoplay** to preview adjacent scenes against the
song. **Replay cut** starts just before the transition. A missing or mistimed
clip stops playback. Turn off Autoplay to loop a single shot.

## 5. Assembly

Assemble the whole song or a continuous opening starting at scene 1.
Resolve gaps and overlaps first. The export uses the original recording.

**Match chained clips** is on by default. At eligible linked cuts, Studio
compares adjacent frames and can ease small jumps in scale or brightness.
Autoplay also checks these joins. The Assembly switch affects the export
only. Source takes stay intact.

**Cost by version** separates estimates for each plan. **All versions** includes
recorded retries and earlier takes. A reused clip counts where the charge
was originally recorded. Provider invoices may differ from estimates.

## 6. Social Media

Download the MP4 or open [Social Media](PUBLISHING.md) to choose a Short,
preview the crop and review the accounts before publishing. Partial exports
stay local. You can also start from a finished MP4 without a Studio project.
