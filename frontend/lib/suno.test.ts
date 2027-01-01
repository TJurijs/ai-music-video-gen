import {describe, expect, it} from "vitest";
import {addSection, draftChanges, draftIssue, emptyDraft, followVersion, reuseVersion, songRequest} from "./suno";

describe("Suno composer", () => {
  const song = {...emptyDraft, title: "Test", lyrics: "One\nTwo", style: "Chamber folk", bpm:"96", key:"A minor", idea:"Hidden"};
  it("preserves line breaks and omits unset options", () => {
    expect(songRequest(song,"key")).toEqual({idempotency_key:"key",confirmed:true,title:"Test",lyrics:"One\nTwo",style:"Chamber folk, 96 BPM, A minor"});
  });
  it("sends a single description in idea mode without draft lyrics", () => {
    expect(songRequest({...song,mode:"description",exclude:"synths"},"key")).toEqual({
      idempotency_key:"key",confirmed:true,title:"Test",description:"Hidden\nChamber folk, 96 BPM, A minor"});
  });
  it("keeps lyrics and vocal settings out of instrumentals", () => {
    expect(songRequest({...song,mode:"instrumental",vocal:"male"},"key")).toEqual({
      idempotency_key:"key",confirmed:true,title:"Test",instrumental:true,style:"Chamber folk, 96 BPM, A minor"});
  });
  it("applies intentional zero settings, duration and vocal direction", () => {
    expect(songRequest({...song,styleInfluence:85,weirdness:0,variety:1,duration:"130",strict:true,exclude:"synths",vocal:"female"},"id")).toMatchObject({
      controls:{style_influence:.85,weirdness:0,variety:1},duration:130,duration_strict:true,negative_style:"synths",vocal_gender:"female"});
    expect(songRequest({...song,duration:"130"},"id").duration_strict).toBe(false);
  });
  it("protects the original lines when marking a section", () => {
    expect(addSection("One\nTwo",4,7,"Verse")).toEqual({text:"One\n[Verse]\nTwo",cursor:15});
    expect(addSection("One",3,3,"Chorus").text).toBe("One\n[Chorus]\n");
  });
  it("validates fields before sending", () => {
    expect(draftIssue(emptyDraft)).toBeTruthy();
    expect(draftIssue({...song,duration:"360"})).toBe("");
    expect(draftIssue({...song,duration:"14"})).toBeTruthy();
    expect(draftIssue({...song,lyrics:"a".repeat(5001)})).toBeTruthy();
    expect(draftIssue({...song,style:"a".repeat(1000)})).toBeTruthy();
    expect(draftIssue({...song,variety:1.2})).toBeTruthy();
    expect(draftIssue({...song,bpm:"123.1"})).toBeTruthy();
    expect(draftIssue({...emptyDraft,mode:"instrumental"})).toBeTruthy();
  });
});

describe("Song versions", () => {
  const row = {id: 5, base: 3, title: "Test", note: "Slower", created_at: "2026-01-01",
    draft: {...emptyDraft, title: "Test", lyrics: "Verse", style: "Folk", weirdness: 0},
    takes: [{id: "first", kept: true, number: 1}, {id: "second", kept: false, number: 2}]};
  const manual = {base: 3, dirty: true, draft: {...emptyDraft, lyrics: "Other", title: "Manual", style: "Pop"}};
  it("only follows new versions when the editor has no local work", () => {
    expect(followVersion({draft: emptyDraft}, row)).toMatchObject({base: 5, ids: ["first","second"], draft: row.draft});
    expect(followVersion(manual,row)).toBe(manual);
    expect(followVersion({draft: emptyDraft, pinned: true, base: 2}, row).base).toBe(2);
    expect(followVersion({draft: emptyDraft, dirty: true}, row).draft).toBe(emptyDraft);
    const pending = {draft: emptyDraft, pending: songRequest(row.draft, "test")};
    expect(followVersion(pending,row)).toBe(pending);
    expect(followVersion({...manual, base: 6, dirty: false},row).base).toBe(6);
  });
  it("can mix lyrics and sound settings without inheriting take IDs or changing saved versions", () => {
    const sound = reuseVersion(manual,row,"sound");
    expect(sound.draft).toMatchObject({lyrics: "Other", title: "Manual", style: "Folk", weirdness: 0});
    expect(sound.ids).toBeUndefined();
    expect(reuseVersion(manual,row,"lyrics").draft).toEqual({...manual.draft, lyrics: "Verse"});
    expect(draftChanges(sound.draft, manual.draft)).toEqual(["style","weirdness"]);
    expect(row.draft.title).toBe("Test");
  });
});
