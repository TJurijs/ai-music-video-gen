# Publish a full video and a Short

[Music Video Studio](../README.md) · [Project guide](GUIDE.md) · [Local data](LOCAL_DATA.md)

Use **Social Media** to cut a highlight, preview both versions and choose up to
six posts across YouTube, TikTok and Instagram. You can try the editor with a
local MP4 before connecting any accounts.

> **Publish starts immediately.** Check the account names, audience and selected
> posts before clicking. YouTube uploads from the shared editor are public.
> [Zernio hosts temporary public copies](https://docs.zernio.com/guides/media-uploads)
> when you publish to TikTok or Instagram.

## Prepare the videos

1. Open **Projects → Social Media → Open MP4** and choose a file with sound
   up to 1 GB. You can also use **Saved videos & exports**, continue from a
   finished **Assembly**, or [import a playlist](#use-an-existing-youtube-playlist).
   Partial assemblies stay local. Studio saves a local copy of each imported
   MP4 and reuses its clips and history if you open the same file again.
2. Seek to the highlight and click **Choose Short**. Drag either end of the
   selection or enter start and end times. The default is 30 seconds, with a
   [maximum of three minutes](https://support.google.com/youtube/answer/15424877).
3. Choose **9:16**, **3:4**, **4:5** or **1:1**. Drag the picture to position
   the crop for the whole clip. If subjects are far apart, try **Keep full
   picture with blurred background**.
4. Click **Listen**, then **Use Short** to render a local preview. Check the
   first and last beats. You can reuse a saved clip or choose **Full video only**.

TikTok and Instagram share a 1080 × 1920 Short with padding where needed.
Full videos keep their original framing, including landscape. Check the
**TikTok & Instagram** preview before sending. [Instagram's media requirements](https://docs.zernio.com/platforms/instagram/media)
can affect how a landscape Reel displays.

## Connect the destinations you use

### YouTube

1. Create a Google **Desktop app** client and enable [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com)
   in the same project. For one Google account, [Personal mode](https://console.cloud.google.com/auth/overview/personal)
   lets the creator sign in. External projects in Testing require a listed test
   user and may require [signing in again after seven days](https://support.google.com/cloud/answer/15549945).
2. Save the client JSON outside the repository. In **Connections → YouTube**,
   choose **Import desktop JSON** or **Enter client details**. Click
   **Connect to YouTube** and [sign in](https://developers.google.com/identity/protocols/oauth2/native-app)
   on the computer running Studio within five minutes. Confirm the channel.
   Studio requests `youtube.upload` and
   `youtube.readonly` to upload videos and check channel details.
3. For Shorts or adding uploads to a playlist, choose **Enable playlists** and
   sign in again. This adds [playlist editing access](https://developers.google.com/youtube/v3/docs/playlistItems/insert)
   through `youtube.force-ssl`. Review the selected playlist before publishing.

**Disconnect** clears local authorization. **Forget client** also removes the
saved client. Published videos stay online. To revoke access at Google, use
[Google Account connections](https://myaccount.google.com/connections).

### TikTok and Instagram

Connect your TikTok account or [Instagram professional account](https://docs.zernio.com/platforms/instagram)
in [Zernio](https://zernio.com/dashboard). Save a [Zernio API key](https://zernio.com/dashboard/api-keys)
under **Connections → Publishing → Zernio**. Check the account names in Studio
before selecting posts. YouTube uses its own connection.

## Review and publish

Under **Publish to**, check **Full** and **Short** for each destination.
Studio skips recorded uploads. Open **Review & edit** to check captions,
titles, playlist and platform settings for this release.

| Destination | Shared editor defaults and requirements |
| --- | --- |
| YouTube | Public, Music category, not made for kids, synthetic content disclosed, subscriber notifications off. A Short requires a playlist and a public full video on the same channel, already live or selected in this release. |
| TikTok | [Public-only connections](https://docs.zernio.com/platforms/tiktok#connection-lanes) use Public. Otherwise choose an audience. Comments, Duet and Stitch start enabled where available. Visibility and interactions apply to both videos. |
| Instagram | Both videos publish as Reels. Feed sharing starts on for the full video and off for the Short. Adjust each separately. |

**Label as AI-generated** starts on for TikTok and Instagram. Each platform has
one setting for both lengths. Review the [Instagram AI label](https://docs.zernio.com/platforms/instagram/fields)
before posting because Studio can only send it at publication.

Choose **Publish all 6 posts** or the button showing your selected count.
Keep Studio running while it checks each result. A Short that points to the
full post waits for that post to publish when you send both together. Verify
the final visibility in YouTube Studio. When both Instagram posts have public
URLs, **Open Reels on your phone** shows a QR code for each post.

For separate uploads, open a local MP4 or finished export and choose
**Individual posts** below the shared editor. This also lets you upload a
private or unlisted YouTube full video. For a YouTube Short, upload the full
video first, then choose **Short clip → Create Short**. Shorts publish publicly
and omit links to private or unlisted originals. For TikTok or Instagram,
choose **Prepare preview** and review each destination separately.

### Titles, captions and hashtags

- **Video title** sets the shared name, including artist credits. Edits apply
  to new posts. **Edit templates** saves defaults in this browser.
- **Hashtags · All platforms** suggests `#AIMusic`, `#MusicVideo` and three
  tags based on the title, credits, language and topic. Existing caption tags
  count toward five. The browser remembers edits per video. **Use suggestions**
  restores automatic tags. YouTube also gets the keywords without `#` by default.
- For a public original, the YouTube Short says “Full video on my channel”
  followed by a [copyable URL](https://support.google.com/youtube/answer/13748639).
  TikTok and Instagram use “Full video on my profile” when a public original
  is available or selected.
- Templates support `{title}`, `{artist}`, `{lyrics}` and `{tags}`. Social
  captions also support `{shortTitle}`, `{hashtags}`, `{profile}` for the
  profile prompt, `{original}` for the same account’s full post URL and
  `{link}` for the public YouTube URL.

### Thumbnails

Under each preview, choose **Thumbnail** to select a frame or use the image
button for a JPEG or PNG up to 2 MB. This browser remembers one choice per
full video and saved Short. It applies to new posts of that version. Leave it
blank for each platform’s default.

Studio sends a frame image to YouTube and its timestamp to Instagram and
[TikTok](https://docs.zernio.com/platforms/tiktok/posts#video-cover). Some TikTok
connections insert an uploaded image at the start. Choose a frame to preserve
timing. Keep Studio running while YouTube processes a Short and its thumbnail.
To change an existing YouTube cover, pick a new image and confirm **Update on
YouTube**. Existing Instagram and TikTok posts stay unchanged.

## Use an existing YouTube playlist

**Social Media → Import playlist** expects one playlist named **AI Music videos**
on the connected channel. **Refresh playlist** checks for changes. Studio pairs
Shorts using upload records, description links and possible title matches.
Review matches before sharing. If a local file is missing, attach your own MP4
or [download your upload from YouTube Studio](https://support.google.com/youtube/answer/56100).
Attach the full video first, then attach the Short or cut another one.

Zernio history may omit older uploads. Under **Files and posting history →
Check existing posts**, mark each version **Already posted** or **To publish**.
These choices stay local. Importing, refreshing and preparing previews never
publish anything.

## Limits, failed posts and replacements

- **Publishing limits** shows separate quotas. Instagram reports its rolling
  quota. Studio estimates [TikTok Business availability](https://docs.zernio.com/platforms/tiktok/posts)
  from the last 24 hours of Zernio receipts. A pair uses two slots. With one
  left, deselect Full to send the Short instead. Greyed out posts stay unsent.
  Retry manually later.
- Leave Studio running for background checks. If an upload is uncertain,
  check YouTube Studio or Zernio before retrying. Studio tries to cancel a
  verified TikTok submission held for the daily cap. Verify any pending entry
  in Zernio. Use **Needs retry** and **Select failed posts only** for failures.
- For a YouTube thumbnail refusal, check the suggested retry time. If the
  channel supplies none, Studio estimates a [24-hour wait](https://support.google.com/youtube/answer/72431?hl=en).
  **Retry thumbnail** sends only the selected image.
- After manually deleting a YouTube Short or an Instagram or TikTok post,
  choose **Check live status → I deleted it → Allow republishing**. Studio
  verifies the deletion before reopening that destination. The original
  YouTube full video stays linked.
