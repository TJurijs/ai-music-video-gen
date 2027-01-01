import {describe, expect, it, vi} from "vitest";
import type {YouTubeShort, YouTubeUpload} from "./api";
import type {SocialPost, SocialVideo} from "./social";
import {
  captionIssue, defaults, failedPost, fitsBudget, interpolate, loadTemplates, missingPreviews, pendingLink, publicLink, receipt,
  destinationKey, releaseCut, releaseDestination, releaseForm, releaseText, youtubeBase, youtubeReceipt, youtubeShortDescription, type Release,
} from "./release";

const song = {title:"My song", lyrics:"Line one\nLine two", tags:"AI music, song", artist:"Alex"};
const parent = {status:"completed", video_id:"id", privacy:"public"} as YouTubeUpload;

describe("manual retries",()=>{
  it("only retries a failed upload for the same account and cut",()=>{
    const account={platform:"tiktok" as const,id:"tt",username:"artist",reconnect:false};
    const video={id:"cut"} as SocialVideo;
    const attempt={platform:"tiktok",account_id:"tt",username:"artist",video_id:"cut",status:"failed"} as SocialPost;
    expect(failedPost([attempt],account,video)).toBe(attempt);
    expect(failedPost([attempt],{...account,username:"different"},video)).toBeUndefined();
    expect(failedPost([attempt],account,{...video,id:"other"})).toBeUndefined();
    for (const status of ["unknown","processing","uploading","published","removed"] as const)
      expect(failedPost([{...attempt,status},attempt],account,video)).toBeUndefined();
  });
  it("never selects two videos with only one opening",()=>{
    expect(fitsBudget(0,"full",false)).toBe(false);
    expect(fitsBudget(0,"short",false)).toBe(false);
    expect(fitsBudget(1,"full",false)).toBe(true);
    expect(fitsBudget(1,"short",true)).toBe(false);
    expect(fitsBudget(1,"short",false)).toBe(true);
    expect(fitsBudget(2,"short",true)).toBe(true);
  });
});

describe("shared thumbnails",()=>{
  const full=new File(["landscape"],"full.jpg",{type:"image/jpeg"});
  const short=new File(["portrait"],"short.png",{type:"image/png"});
  it("uses the chosen files for YouTube and keeps offsets local to each video",()=>{
    const form=releaseForm({full:{},short:{},posts:[{format:"short"},{format:"full"}]} as Release,
      {full:{file:full,frameMs:17230},short:{file:short,frameMs:0}});
    expect(form.get("full_thumbnail")).toBe(full);
    expect(form.get("short_thumbnail")).toBe(short);
    expect(form.get("short_frame_ms")).toBe("0");
    expect(form.get("full_frame_ms")).toBe("17230");
  });
  it("omits unselected covers and avoids uploading an image for a social frame",()=>{
    const model={posts:[{format:"short"}]} as Release;
    const form=releaseForm(model,{full:{file:full},short:{file:short,frameMs:315}});
    expect([...form.keys()]).toEqual(["metadata","short_frame_ms"]);
    expect(releaseForm(model,{short:{file:short}}).get("short_thumbnail")).toBe(short);
    expect([...releaseForm(model,{short:{file:null}}).keys()]).toEqual(["metadata"]);
  });
});

describe("release templates",()=>{
  it("preserves the full title and credits on all six new posts",()=>{
    const title = "Имя твоё (Борис Голубчик)";
    const fields = releaseText(defaults, {...song,title,tags:"поэзия"}, "", {}, {}, {instagram:true,tiktok:true});
    const line = "#AIMusic #MusicVideo #БорисГолубчик #ИмяТвоё #Поэзия";
    for (const key of ["youtube-full","youtube-short"] as const)
      expect(fields[key]).toBe(title);
    for (const key of ["instagram-full","tiktok-full"] as const)
      expect(fields[key]).toBe(title+"\n\n"+line);
    for (const key of ["instagram-short","tiktok-short"] as const)
      expect(fields[key]).toBe(title+"\n\nFull video on my profile\n\n"+line);
  });
  it("previews the public full video URL on a separate line in the YouTube Short description",()=>{
    expect(youtubeShortDescription(publicLink(parent,false))).toBe("Full video on my channel\nhttps://www.youtube.com/watch?v=id");
    expect(youtubeShortDescription(publicLink(null,true))).toBe("Full video on my channel\n[Full video URL added after upload]");
  });
  it("uses profile directions by default without including a URL on Instagram and TikTok",()=>{
    const fields = releaseText(defaults, song, publicLink(null,true), {"youtube-full":"Another name"},
      {instagram:"{fullPost}",tiktok:"https://www.tiktok.com/@artist/video/10"});
    expect(fields["youtube-short"]).toBe("Another name");
    const tags = "#AIMusic #MusicVideo #AnotherName #Alex #Music";
    expect(fields["tiktok-full"]).toBe("Another name\n\n"+tags);
    expect(fields["instagram-short"]).toBe("Another name\n\nFull video on my profile\n\n"+tags);
    expect(fields["tiktok-short"]).toBe(fields["instagram-short"]);
    const one = releaseText(defaults,song,"",{}, {},{instagram:true});
    expect(one["instagram-short"]).toBe("My song\n\nFull video on my profile\n\n"+tags.replace("#AnotherName","#MySong"));
    expect(one["tiktok-short"]).toBe(one["tiktok-full"]);
  });
  it("supports URLs in explicitly customized templates",()=>{
    const custom={...defaults,"instagram-short":"{shortTitle}\n\n{original}","tiktok-short":"{shortTitle}\n\n{original}"};
    const fields = releaseText(custom, song, publicLink(null,true), {"youtube-full":"Another name"},
      {instagram:"{fullPost}",tiktok:"https://www.tiktok.com/@artist/video/10"});
    expect(fields["youtube-short"]).toBe("Another name");
    expect(fields["tiktok-full"]).toMatch(/^Another name\n\n#AIMusic /);
    const line = "#AIMusic #MusicVideo #AnotherName #Alex #Music";
    expect(fields["instagram-short"]).toBe("Another name\n\nFull video on my profile\n{fullPost}\n\n"+line);
    expect(fields["tiktok-short"]).toBe("Another name\n\nFull video on my profile\nhttps://www.tiktok.com/@artist/video/10\n\n"+line);
    expect(captionIssue(fields["instagram-short"],pendingLink)).toContain("Select");
    expect(captionIssue(fields["instagram-short"],pendingLink,"{fullPost}")).toBe("");
    expect(captionIssue("x".repeat(1950)+"{fullPost}","","{fullPost}")).toContain("Shorten");
    expect(fields.description).toBe(song.lyrics+"\n\n"+line);
    expect(fields.tags).toBe("AIMusic, MusicVideo, AnotherName, Alex, Music");
  });
  it("never adds private, unlisted, failed or pending links",()=>{
    for (const data of [{...parent,privacy:"unlisted"},{...parent,privacy:"private"},{...parent,status:"failed" as const},null]){
      const url = publicLink(data,false);
      expect(youtubeShortDescription(url)).toBe("");
      expect(releaseText(defaults,song,url)["tiktok-short"]).toBe("My song\n\n#AIMusic #MusicVideo #MySong #Alex #Music");
      expect(captionIssue("see "+pendingLink,url)).toContain("public");
    }
    expect(publicLink(parent,false)).toBe(youtubeBase+"id");
    expect(captionIssue("x".repeat(2150)+pendingLink,pendingLink)).toContain("Shorten");
  });
  it("separates reusable patterns from one-off edits",()=>{
    const template = {...defaults,"youtube-full":"{title} · {artist}","instagram-short":"{shortTitle} #music\n{link}"};
    const text=releaseText(template,song,publicLink(parent,false),{"youtube-short":"Clip","tiktok-short":"Override"});
    expect(text["youtube-full"]).toBe("My song · Alex");
    expect(text["instagram-short"]).toBe("Clip #music\nFull video "+youtubeBase+"id\n\n#AIMusic #MusicVideo #MySongAlex #Alex");
    expect(text["tiktok-short"]).toBe("Override\n\n#AIMusic #MusicVideo #MySongAlex #Alex #Music");
    expect(interpolate("{title} {foo}",{title:"{artist}",artist:"A"})).toBe("{artist} {foo}");
    expect(template["youtube-short"]).toBe("{title}");
  });
  it("updates the former default without replacing custom templates",()=>{
    const old = {...defaults,"tiktok-short":"{shortTitle}\n\n{link}","instagram-short":"My teaser {link}"};
    vi.stubGlobal("localStorage",{getItem:(key:string)=>key.endsWith("v1")?JSON.stringify(old):null});
    try { expect(loadTemplates()).toEqual({...defaults,"instagram-short":"My teaser {link}"}); }
    finally { vi.unstubAllGlobals(); }
  });
  it("adds hashtags to previous defaults and respects custom or explicitly cleared templates",()=>{
    const old = {...defaults,"tiktok-full":"{title}","tiktok-short":"{shortTitle}\n\n{profile}",
      "instagram-full":"{title} #MyOwn","instagram-short":"{shortTitle}\n\n{original}"};
    let version = "v2";
    vi.stubGlobal("localStorage",{getItem:(key:string)=>key.endsWith(version)?JSON.stringify(old):null});
    try {
      expect(loadTemplates()).toEqual({...old,"tiktok-full":defaults["tiktok-full"],"tiktok-short":defaults["tiktok-short"]});
      version = "v3";
      expect(loadTemplates()).toEqual(old);
    } finally { vi.unstubAllGlobals(); }
  });
  it("migrates the old URL default once and preserves a newly chosen custom URL",()=>{
    const old = {...defaults,"instagram-short":"{shortTitle}\n\n{original}"};
    let updated=false;
    vi.stubGlobal("localStorage",{getItem:(key:string)=>updated || key.endsWith("v1")?JSON.stringify(old):null});
    try {
      expect(loadTemplates()["instagram-short"]).toEqual(defaults["instagram-short"]);
      updated=true;
      expect(loadTemplates()["instagram-short"]).toEqual(old["instagram-short"]);
    } finally { vi.unstubAllGlobals(); }
  });
  it("falls back safely when browser settings are incomplete",()=>{
    vi.stubGlobal("localStorage",{getItem:()=>JSON.stringify({tags:123})});
    try { expect(loadTemplates()).toEqual(defaults); } finally { vi.unstubAllGlobals(); }
  });
  it("holds the current selection until its own cut is ready",()=>{
    const old = {id:"old",url:"old.mp4",video_id:"uploaded"} as YouTubeShort;
    const pending = {id:"new",url:null,status:"rendering"} as YouTubeShort;
    expect(releaseCut([old],"new",true).clip).toBeUndefined();
    expect(releaseCut([pending,old],"new",true).missing).toBe(true);
    expect(releaseCut([{...pending,status:"failed"},old],"",false).clip).toBeUndefined();
    const ready = {...pending,status:"ready" as const,url:"new.mp4"};
    expect(releaseCut([ready,old],"new",true).clip).toBe(ready);
    expect(releaseCut([ready,old],"",true).clip).toBe(old);
    expect(releaseCut([ready,old],"",false).clip).toBe(ready);
    expect(releaseCut([pending,old],"old",true).clip).toBe(old);
  });
  it("requires a fresh selection if the account ID or handle changes",()=>{
    const account={platform:"instagram" as const,id:"1",username:"artist",reconnect:false};
    const other={...account,id:"2"};
    const key=destinationKey(account);
    expect(releaseDestination([account])).toBe(account);
    expect(releaseDestination([account,other])).toBeUndefined();
    expect(releaseDestination([other],key)).toBeUndefined();
    expect(releaseDestination([{...account,username:"changed"}],key)).toBeUndefined();
    expect(releaseDestination([other,account],key)).toBe(account);
  });
  it("keeps an archived Short out of releases, including stale browser selections",()=>{
    const old = {id:"old",url:"old.mp4",video_id:null,status:"removed",removed_video_id:"yt-old"} as YouTubeShort;
    const next = {id:"next",url:"new.mp4",status:"ready"} as YouTubeShort;
    expect(releaseCut([old],"",true)).toEqual({cuts:[],clip:undefined,missing:false});
    expect(releaseCut([old,next],"",true).clip).toBeUndefined();
    expect(releaseCut([next,old],"old",true).clip).toBeUndefined();
    expect(releaseCut([next,old],"",true).clip).toBe(next);
  });
  it("prepares each missing size once and avoids in-progress renders",()=>{
    const items=[{source:"full",status:"rendering"},{source:"one",status:"ready",url:"url"},{source:"two",status:"failed"}] as SocialVideo[];
    expect(missingPreviews(["full","two","one","two","three"],items)).toEqual(["two","three"]);
  });
  it("skips sent and uncertain items for the same account and video only",()=>{
    const video={id:"full"} as SocialVideo;
    const post={platform:"tiktok",video_id:"full",account_id:"artist",status:"unknown"} as SocialPost;
    expect(receipt([post],"tiktok","artist",video)).toBe(post);
    expect(receipt([post],"tiktok","other",video)).toBeUndefined();
    expect(receipt([{...post,status:"failed"}],"tiktok","artist",video)).toBeUndefined();
    expect(receipt([{...post,status:"removed"}],"tiktok","artist",video)).toBeUndefined();
    expect(receipt([{...post,status:"removed"},post],"tiktok","artist",video)).toBe(post);
    expect(youtubeReceipt(parent)).toBe("Uploaded");
    expect(youtubeReceipt({...parent,video_id:null,status:"running",progress:35})).toBe("Uploading 35%");
  });
});
