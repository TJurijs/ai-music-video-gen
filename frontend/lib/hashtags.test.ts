import {describe, expect, it} from "vitest";
import {hashtagLine, parseHashtags, suggestedHashtags} from "./hashtags";
import {defaults, releaseText, youtubeShortDescription} from "./release";
import {initialCaption} from "./social";

describe("social hashtags",()=>{
  it.each([
    ["Из Седьмой Северной элегии - Ахматова", "", "#Ахматова #Элегия #Поэзия"],
    ["Одиночество — Бродский.", "стихи", "#Бродский #Одиночество #Поэзия"],
    ["Я пришёл к старику берберу - Полозкова", "поэзия", "#Полозкова #ЯПришёлКСтарикуБерберу #Поэзия"],
    ["Имя твоё (Борис Голубчик)", "поэзия", "#БорисГолубчик #ИмяТвоё #Поэзия"],
    ["Lines Inscribed Upon a Cup Formed from a Skull - Lord Byron", "English poetry", "#LordByron #Skull #Poetry"],
    ["River Light by June Moss", "english poetry", "#JuneMoss #RiverLight #Poetry"],
    ["Sea | Poem by Sara Teasdale", "", "#SaraTeasdale #Sea #Poetry"],
    ["Morning (Poem by: Emily Bell)", "", "#EmilyBell #Morning #Poetry"],
    ["Лес — Стихи: Ирина Дуб", "", "#ИринаДуб #Лес #Поэзия"],
    ["Poe Street", "Jazz, City pop", "#PoeStreet #Jazz #CityPop"],
    ["Blue (Alex Rose)", "indie", "#AlexRose #Blue #Indie"],
  ])("suggests two shared and three specific tags for %s", (title,topics,expected)=>{
    expect(suggestedHashtags(title,"",topics).join(" ")).toBe("#AIMusic #MusicVideo "+expected);
  });
  it.each(["Unknown", "author unknown", "Anonymous", "Traditional", "N/A", "Unknown artist", "Аноним", "Неизвестный автор", "Автор неизвестен"])(
    "leaves out %s even if repeated in keywords", placeholder=>{
      expect(suggestedHashtags("Winter Light ("+placeholder+")",placeholder,placeholder+", acoustic, English poetry").slice(2))
        .toEqual(["#WinterLight","#Poetry","#Acoustic"]);
    });
  it("uses explicit credits and language if available, without publishing private text",()=>{
    expect(suggestedHashtags("At Dawn","","",{topics:["jazz"],language:"en-GB",credit:"Poem by: Jane Doe"}).slice(2))
      .toEqual(["#JaneDoe","#AtDawn","#Poetry"]);
    expect(suggestedHashtags("Le Lac","","",{language:"fr",topics:["poetry","chanson"]}).slice(2))
      .toEqual(["#LeLac","#Poetry","#Chanson"]);
    expect(suggestedHashtags("At Dawn","","",{details:"An English poem\nAuthor: Mary Field\nPrivate note"}).slice(2))
      .toEqual(["#MaryField","#AtDawn","#Poetry"]);
    expect(suggestedHashtags("Le Lac","","poetry, chanson").slice(2)).toEqual(["#LeLac","#Poetry","#Chanson"]);
    expect(suggestedHashtags("Зима","","",{details:"Слова на экране в конце"}).join(" ")).not.toContain("Экране");
  });
  it("normalizes imported poetry keywords and prefers the video's audio language",()=>{
    for (const [language,expected] of [["ru-RU","#Поэзия"],["en","#Poetry"]]) {
      const tags = suggestedHashtags("Зима","","English poetry, русская поэзия",{
        topics:["#РусскаяПоэзия", "Russian Poetry", "EnglishPoetry", "jazz"],language,
      });
      expect(tags.slice(2)).toEqual(["#Зима",expected,"#Jazz"]);
    }
  });
  it.each([
    ["ru-RU","Русская музыка","#Музыка"],
    ["en-GB","#EnglishMusic","#Music"],
    ["lv","Latviešu mūzika","#Mūzika"],
    ["uk","Українська музика","#Музика"],
    ["es","Música española","#Música"],
    ["fr","French music","#Musique"],
    ["de","Deutsche Musik","#Musik"],
    ["it","Musica italiana","#Musica"],
  ])("keeps the plain music tag for %s and preserves genres",(language,topic,music)=>{
    const tags=suggestedHashtags("Winter","","Piano music",{language,topics:[topic,"#РусскаяМузыка","English Music"]});
    expect(tags.slice(2)).toEqual(["#Winter",music,"#PianoMusic"]);
    expect(suggestedHashtags("Winter","","",{language})).toContain(music);
  });
  it("uses unqualified music tags for sparse metadata and keeps manual choices intact",()=>{
    expect(suggestedHashtags("Зима")).toEqual(["#AIMusic","#MusicVideo","#Зима","#Музыка","#Песня"]);
    expect(suggestedHashtags("Зима","","#РусскаяМузыка, музыка, джаз").slice(2)).toEqual(["#Зима","#Музыка","#Джаз"]);
    expect(suggestedHashtags("Winter","","English music, rock music").slice(2)).toEqual(["#Winter","#Music","#RockMusic"]);
    expect(suggestedHashtags("Зима","","Українська музика, music, джаз").slice(2)).toEqual(["#Зима","#Музика","#Джаз"]);
    expect(parseHashtags("#РусскаяМузыка #FrenchMusic").tags).toEqual(["#РусскаяМузыка","#FrenchMusic"]);
  });
  it("uses local topics and keeps batch and individual captions in sync",()=>{
    const song = {title:"Under the Bridge", artist:"Alex", tags:"AI music video, AI music, music video, song, Alex, jazz, duet", lyrics:""};
    const fields = releaseText(defaults,song,"",{}, {},{instagram:true,tiktok:true});
    expect(fields["instagram-full"]).toBe(song.title+"\n\n#AIMusic #MusicVideo #UnderTheBridge #Alex #Jazz");
    for (const platform of ["tiktok","instagram"] as const) {
      expect(fields[platform+"-short" as "tiktok-short"|"instagram-short"]).toBe(initialCaption(song.title,true,true,suggestedHashtags(song.title,song.artist,song.tags)));
    }
    expect(fields.tags).toBe("AIMusic, MusicVideo, UnderTheBridge, Alex, Jazz");
    expect(fields.description).toBe("#AIMusic #MusicVideo #UnderTheBridge #Alex #Jazz");
  });
  it("applies manual choices across all six posts, including after a one-off edit",()=>{
    const song = {title:"Under the Bridge", artist:"Alex", tags:"youtube", lyrics:""};
    const {tags,issue} = parseHashtags("AIMusic #MusicVideo, #Café #поэзия #Jazz #jazz");
    const line = "#AIMusic #MusicVideo #Café #поэзия #Jazz";
    expect(issue).toBe("");
    expect(tags.join(" ")).toBe(line);
    const fields = releaseText(defaults,song,"",{}, {},{instagram:true,tiktok:true},tags);
    for (const key of ["instagram-full","tiktok-full","instagram-short","tiktok-short"] as const) {
      expect(fields[key]).toBe(initialCaption(song.title,key.endsWith("-short"),true,tags));
      expect(fields[key].endsWith(line)).toBe(true);
    }
    expect(fields.tags).toBe("AIMusic, MusicVideo, Café, поэзия, Jazz");
    expect(fields.description).toBe(line);
    expect(youtubeShortDescription("https://example.org",fields.shortHashtags)).toBe("Full video on my channel\nhttps://example.org\n\n"+line);
    expect(fields["youtube-full"]).toBe(song.title);
    const edited = releaseText(defaults,song,"",{"instagram-full":"Hand-written",description:"Credits"}, {},{},tags);
    expect(edited.bodies["instagram-full"]).toBe("Hand-written");
    expect(edited["instagram-full"]).toBe("Hand-written\n\n"+line);
    expect(edited.description).toBe("Credits\n\n"+line);
    const changed = releaseText(defaults,song,"",{"instagram-full":edited.bodies["instagram-full"]}, {},{},["#New"]);
    expect(changed["instagram-full"]).toBe("Hand-written\n\n#New");
    expect(releaseText(defaults,song,"",{}, {},{},[])["tiktok-full"]).toBe(song.title);
    expect(parseHashtags(line+" #Extra").issue).toContain("five");
    expect(parseHashtags("##broken").issue).toBeTruthy();
  });
  it("respects existing hashtags and user edits",()=>{
    const title = "Night #aimusic #LoFi";
    const suggestions = suggestedHashtags(title);
    expect(hashtagLine(title,suggestions)).toBe("#MusicVideo #Night #NightMusic");
    const edit = "My caption #Custom";
    const fields = releaseText(defaults,{title,artist:"",tags:"",lyrics:""},"",{"instagram-short":edit});
    expect(fields.bodies["instagram-short"]).toBe(edit);
    expect(fields["instagram-short"]).toBe(edit+"\n\n#AIMusic #MusicVideo #Night #NightMusic");
    expect(fields.description).toBe("#MusicVideo #Night #NightMusic");
    expect(fields.shortHashtags).toBe(fields.description);
    expect(fields["tiktok-full"]).toBe(title+"\n\n#MusicVideo #Night #NightMusic");
    expect(hashtagLine("#a #b #c #d #e",suggestions)).toBe("");
  });
  it("returns five unique tags even with repeated or sparse metadata",()=>{
    for (const title of ["🎼","Foxtrot","119","Вечный Воитель","One Song","Music Video","a".repeat(200)]) {
      const tags = suggestedHashtags(title,title,"AI music, #aiMusic, song");
      expect(new Set(tags.map(t=>t.toLowerCase())).size).toBe(5);
      expect(tags.every(t=>/^#[\p{L}\p{M}\p{N}]+$/u.test(t))).toBe(true);
    }
    expect(initialCaption("",true,true)).toBe("");
  });
});
