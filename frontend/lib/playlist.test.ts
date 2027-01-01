import {describe, expect, it} from "vitest";
import {blocked, countPosts, filters, playlistInterval, publishing, type LibraryVideo} from "./playlist";

const song:LibraryVideo={
  id:"id",title:"Song",duration:122,filename:"song.mp4",privacy:"public",shorts:[],
  assembly:null,project_id:null,url:null,source:null,has_clip:false,
  accounts:[{id:"tt",platform:"tiktok",username:"artist",candidate:null,full:"unmatched",short:"posted"},
    {id:"ig",platform:"instagram",username:"artist",candidate:null,full:"review",short:"unknown"}],
};

describe("playlist sync",()=>{
  it("finds failed destinations without suggesting a retry for an uncertain upload",()=>{
    expect(filters["Needs retry"](song)).toBe(false);
    expect(filters["Needs retry"]({...song,thumbnail_errors:["full"]})).toBe(true);
    expect(countPosts({...song,thumbnail_errors:["full","short"]})).toEqual(countPosts(song));
    expect(filters["Needs retry"]({...song,accounts:[{...song.accounts[0],full:"failed"}]})).toBe(true);
    expect(filters["Needs retry"]({...song,accounts:[{...song.accounts[0],full:"processing"}]})).toBe(false);
  });
  it("follows work on any song without opening it and slows down after completion",()=>{
    const snapshot=(row:LibraryVideo)=>({items:[song,row]});
    for (const status of ["uploading","submitting","processing"] as const){
      const active={...song,accounts:[{...song.accounts[0],short:status}]};
      expect(publishing(active)).toBe(true);
      expect(countPosts(active)).toBe(1);
      expect(playlistInterval(snapshot(active),false)).toBe(3000);
    }
    expect(playlistInterval(snapshot({...song,short_activity:"running"}),false)).toBe(3000);
    expect(playlistInterval(snapshot({...song,short_activity:"rendering"}),true)).toBe(3000);
    expect(playlistInterval(snapshot(song),false)).toBe(30000);
    expect(playlistInterval(null,false)).toBe(false);
  });
  it("counts confirmed slots and holds ambiguous matches for review",()=>{
    expect(countPosts(song)).toBe(2);
    expect(blocked(song,"tt","full")).toBe("");
    expect(blocked(song,"tt","short")).toBe("Published");
    expect(blocked(song,"ig","full")).toBe("Check history");
    expect(blocked(song,"new","full")).toBe("Refresh library");
  });
  it("distinguishes existing clips, uncertain matches and missing local files",()=>{
    const clip={id:"s",title:"Song",duration:30,method:"title" as const};
    expect(filters["Needs Short"](song)).toBe(true);
    expect(filters["Both versions"](song)).toBe(false);
    const maybe={...song,url:"full",shorts:[clip]};
    expect(filters["Needs Short"](maybe)).toBe(false);
    expect(filters["Needs files"](maybe)).toBe(true);
    expect(countPosts(maybe)).toBe(2);
    const complete:LibraryVideo={...maybe,shorts:[{...clip,method:"confirmed",local:true}],has_clip:true,
      accounts:song.accounts.map(a=>({...a,full:"posted",short:"published"}))};
    expect(filters["Needs files"](complete)).toBe(false);
    expect(filters["Both versions"](complete)).toBe(true);
    expect(filters.Complete(complete)).toBe(true);
    expect(countPosts(complete)).toBe(6);
  });
});
