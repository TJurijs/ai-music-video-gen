import {expect, it} from "vitest";
import {allowedInteractions, initialCaption, nextSlots, onProfile, originalPost, reelPair, slotTime, tiktokVisibility, videoIssue, type SocialPost, type SocialVideo} from "./social";
import {stage, nextStep} from "./studioWorkflow";

const video: SocialVideo = {id:"id", source:"full", url:"/video.mp4", size:1000, duration_ms:125000, status:"ready", message:null};

it("keeps local retry times concise today and shows dates across midnight",()=>{
  const now=new Date(2026,11,28,12);
  const next_at=new Date(2026,11,28,22,27,34).toISOString();
  const pair_at=new Date(2026,11,28,23,59,15).toISOString();
  const info={allowed:false,seconds:60,privacy:[],comments:true,duet:true,stitch:true,next_at,pair_at};
  expect(nextSlots(info,now)).toBe("Next ~22:28 · Full + Short ~"+slotTime(pair_at));
});

it("keeps the existing assembly link and opens social only after a full render", () => {
  expect(stage.export).toBe(5);
  expect(nextStep(stage.export, true, true, true, true)).toBe(stage.social);
  expect(nextStep(stage.export, true, true, true, false)).toBeNull();
  expect(nextStep(stage.social, true, true, true, true)).toBeNull();
});
it("links a short to the public full post on the selected account only", () => {
  const account={id:"artist",platform:"instagram" as const,username:"music",reconnect:false};
  const link="https://www.instagram.com/reel/abc/";
  const posts:SocialPost[]=[{...account,account_id:"artist",video_id:"id",status:"published",share_url:link,
    message:null,url:link,caption:"Full title",remote_id:"published"}];
  const tags = "#AIMusic #MusicVideo #FullTitle #Music #MusicVisuals";
  expect(initialCaption("Full title",true,onProfile(posts,account,video))).toBe("Full title\n\nFull video on my profile\n\n"+tags);
  expect(onProfile([{...posts[0],linkable:false}],account,video)).toBe(false);
  expect(onProfile(posts,{...account,id:"other"},video)).toBe(false);
  expect(originalPost(posts,{...account,id:"other"},video)).toBe("");
  expect(originalPost(posts,{...account,username:"other"},video)).toBe("");
  expect(originalPost(posts,{...account,platform:"tiktok"},video)).toBe("");
  expect(originalPost(posts,account,{...video,source:"clip"})).toBe("");
  expect(initialCaption("Full title",true,false)).toBe("Full title\n\n"+tags);
  expect(initialCaption("Full title",false,true)).toBe("Full title\n\n"+tags);
});
it("uses Public for public-only TikTok connections and checks other audiences against the selected account",()=>{
  const everyone={value:"PUBLIC_TO_EVERYONE",label:"Public"};
  const privateOption={value:"SELF_ONLY",label:"Only me"};
  const info={allowed:true,seconds:60,privacy:[everyone],comments:true,duet:false,stitch:true};
  expect(tiktokVisibility(info,"")).toEqual(everyone);
  expect(tiktokVisibility(info,privateOption.value)).toBeUndefined();
  expect(tiktokVisibility(undefined,"")).toBeUndefined();
  expect(tiktokVisibility({...info,privacy:[privateOption]},"")).toBeUndefined();
  const choice={...info,privacy:[everyone,privateOption]};
  expect(tiktokVisibility(choice,"")).toBeUndefined();
  expect(tiktokVisibility(choice,privateOption.value)).toEqual(privateOption);
});
it("only enables available TikTok interactions and honors individual choices",()=>{
  const info={allowed:true,seconds:60,privacy:[],comments:true,duet:false,stitch:true};
  const none={comments:false,duet:false,stitch:false};
  expect(allowedInteractions(undefined)).toEqual(none);
  expect(allowedInteractions(info,none)).toEqual(none);
  expect(allowedInteractions(info)).toEqual({comments:true,duet:false,stitch:true});
  expect(allowedInteractions(info,{comments:false,duet:true,stitch:true})).toEqual({...none,stitch:true});
  expect(allowedInteractions({...info,duet:true})).toEqual({comments:true,duet:true,stitch:true});
});
it("only offers QR codes for the exact published Instagram pair",()=>{
  const account={id:"artist",platform:"instagram" as const,username:"music",reconnect:false};
  const cut={...video,id:"short",source:"cut"};
  const fullUrl="https://www.instagram.com/reel/abc/";
  const shortUrl="https://www.instagram.com/reel/def/";
  const full={...account,account_id:"artist",video_id:"id",status:"published" as const,share_url:fullUrl,
    message:null,url:fullUrl,caption:"Full title",remote_id:"published"};
  const short={...full,id:"s",video_id:cut.id,url:shortUrl,share_url:shortUrl};
  expect(reelPair([short,full],account,video,cut)).toEqual({shortUrl,fullUrl});
  for (const changes of [{account_id:"other"},{username:"other"},{status:"processing" as const},
      {video_id:"unknown"},{share_url:"https://example.com/reel/abc/"},{share_url:fullUrl},{share_url:null}]){
    expect(reelPair([full,{...short,...changes}],account,video,cut)).toBeUndefined();
  }
});
it("checks each account's limits before publishing", () => {
  expect(videoIssue("instagram", video)).toBe("");
  expect(videoIssue("tiktok",video,{seconds:60, allowed:true, comments:false,duet:false,stitch:false,privacy:[]})).toContain("60");
  expect(videoIssue("instagram",{...video,size:301000000})).toContain("large");
  expect(videoIssue("instagram",{...video,duration_ms:2999})).toContain("3 and");
  expect(videoIssue("tiktok",{...video,url:null})).toContain("missing");
});
