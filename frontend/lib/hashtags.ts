const shared = ["AIMusic", "MusicVideo"];
const hashtag = /(?:^|[\s,])#([\p{L}\p{M}\p{N}_]+)/gu;
const words = (value:string) => value.match(/[\p{L}\p{N}][\p{L}\p{M}\p{N}]*/gu) ?? [];
const compact = (value:string) => words(value).map(word=>word[0].toUpperCase()+word.slice(1)).join("");
const missing = /^(?:author|artist|poet|lyrics|by)?(?:unknown|anon(?:ymous|yme)?|an[oó]nim[oa]|uncredited|traditional|na|none|null)(?:artist|author|poet)?$/iu;
const missingRu = /^(?:автор|исполнитель|поэт)?(?:неизвестен|неизвестный|неизвестно|аноним|анонимный|народн(?:ая|ые))(?:автор|исполнитель|поэт|слова)?$/iu;
const generic = /^(?:aimusic(?:video)?|musicvideo|song|ииклип|русскаяпесня|official(?:music)?video|lyrics?(?:video)?|shorts?|4k|hd|officialaudio|viral|fyp|foryou(?:page)?)$/i;
const creditPrefix = /^(?:(?:poem|poetry|lyrics|words|written)\s+by|poet|author|стихи|автор(?: текста| стихов)?|слова|на стихи)(?:\s*[:–—-]\s*|\s+)/iu;
const explicitCredit = /^(?:(?:poem|poetry|lyrics|words|written)\s+by\b|(?:poet|author|стихи|автор(?: текста| стихов)?|слова)\s*[:–—-])/iu;
const englishPoetryCue = /\b(?:poetry|poems?|sonnets?|elegy|poet)\b/i;
const russianPoetryCue = /поэзи[яию]|стихи|стихов|стихотворени|элеги[ияю]|сонет/iu;
// Older YouTube keywords may already include a language prefix.
const poetryTopic = /^(?:(?:english|russian)?(?:poetry|poems?)|(?:русская|английская)?по[эе]зия|стихи)$/iu;

// Only exact language labels are generic. Keep genre tags such as PianoMusic.
const musicTopics: Record<string, string[]> = {
  en:["Music","EnglishMusic","BritishMusic","AmericanMusic","АнглийскаяМузыка"],
  ru:["Музыка","РусскаяМузыка","РоссийскаяМузыка","МузыкаНаРусском","RussianMusic"],
  uk:["Музика","УкраїнськаМузика","УкраинскаяМузыка","UkrainianMusic"],
  be:["Музыка","БеларускаяМузыка","BelarusianMusic"],
  lv:["Mūzika","LatviešuMūzika","LatvianMusic"],
  lt:["Muzika","LietuviškaMuzika","LithuanianMusic"],
  et:["Muusika","EestiMuusika","EstonianMusic"],
  fr:["Musique","MusiqueFrançaise","FrenchMusic"],
  es:["Música","MúsicaEspañola","MúsicaEnEspañol","SpanishMusic"],
  pt:["Música","MúsicaPortuguesa","PortugueseMusic"],
  de:["Musik","DeutscheMusik","GermanMusic"],
  it:["Musica","MusicaItaliana","ItalianMusic"],
  pl:["Muzyka","PolskaMuzyka","PolishMusic"],
  nl:["Muziek","NederlandseMuziek","DutchMusic"],
  sv:["Musik","SvenskMusik","SwedishMusic"],
  fi:["Musiikki","SuomalainenMusiikki","FinnishMusic"],
  tr:["Müzik","TürkçeMüzik","TurkishMusic"],
  ja:["音楽","日本の音楽","日本音楽","JapaneseMusic"],
  zh:["音乐","中文音乐","中国音乐","ChineseMusic"],
  ko:["음악","한국음악","KoreanMusic"],
  ar:["موسيقى","موسيقىعربية","ArabicMusic"],
  hi:["संगीत","हिंदीसंगीत","HindiMusic"],
};
const musicAliases = new Map(Object.values(musicTopics).flatMap(([music,...names])=>
  [music,...names].map(name=>[name.toLowerCase(),music] as const)));

type HashtagContext = {topics?:string[]; language?:string; credit?:string; details?:string};

// A title may already include a credit, a format label or both. Leave the
// published title intact and split only the copy used to suggest hashtags.
function partsOfTitle(title:string) {
  const clean = title.normalize("NFC").replace(hashtag, " ").trim();
  const parts = clean.replace(/\s+\(([^()]+)\)$/u," | $1").split(/\s+[-–—|]\s+/u);
  const inline = parts[0].match(/^(.+?)\s+(?:(?:[Pp]oem|[Pp]oetry|[Ll]yrics|[Ww]ritten)\s+)?[Bb]y:?\s+(\p{Lu}[^,|]*)$/u);
  if (inline) parts.splice(0,1,inline[1],inline[2]);
  const [work="", ...labels] = parts;
  return {work, labels, clean};
}

export function suggestedHashtags(title:string, artist="", topics="", context:HashtagContext={}) {
  const {work,labels,clean} = partsOfTitle(title);
  const keywords = [...(context.topics??[]), ...topics.split(",")].map(t=>t.trim()).filter(Boolean);
  const credit = context.credit || context.details?.split(/\r?\n/).find(line=>explicitCredit.test(line.trim()) && line.length<=70);
  const clues = [clean,credit,...keywords,context.details].filter(Boolean).join("\n");
  const language = context.language?.split(/[-_]/)[0].toLowerCase();
  const russian = language ? language==="ru" : /[а-яё]/i.test(work) || /русская\s*(песня|поэзия|музыка)/i.test(clues);
  // Prefer audio metadata. Without it, an imported localized tag is a better
  // clue than the alphabet alone (several languages share Cyrillic).
  const topicMusic = keywords.map(k=>musicAliases.get(compact(k.normalize("NFC")).toLowerCase()))
    .find(tag=>tag && tag!=="Music");
  const music = (language && musicTopics[language]?.[0]) || topicMusic || (russian ? "Музыка" : "Music");
  const tags = new Map<string,string>();
  function add(value:string) {
    const raw = compact(value.normalize("NFC"));
    const tag = poetryTopic.test(raw) ? (russian ? "Поэзия" : "Poetry") :
      musicAliases.has(raw.toLowerCase()) ? music : raw;
    if (!tag || tag.length>32 || !/\p{L}/u.test(tag) || missing.test(tag) || missingRu.test(tag) || generic.test(tag) ||
        /(?:https?:|www\.|@|[<>{}])/i.test(value)) return;
    if (!tags.has(tag.toLowerCase())) tags.set(tag.toLowerCase(), "#"+tag);
  }
  for (const tag of shared) tags.set(tag.toLowerCase(), "#"+tag);
  // Only use supplied names. A credit alone doesn't establish a genre.
  const name = [credit,...labels,...keywords.filter(k=>explicitCredit.test(k))].find(label=>label &&
    !generic.test(compact(label)) && !poetryTopic.test(compact(label)) && !musicAliases.has(compact(label).toLowerCase()));
  if (name) add(name.trim().replace(creditPrefix,""));

  const poetry = englishPoetryCue.test(clues) || russianPoetryCue.test(clues) ||
    [...labels,...keywords].some(k=>poetryTopic.test(compact(k)));
  if (/элеги[ияю]/i.test(work)) add("Элегия");
  else if (/^баллада(?:$|[.\s])/i.test(work)) add("Баллада");
  else if (compact(work).length<=32) add(work);
  else {
    const terms = words(work).filter(w=>w.length>=4 && !generic.test(w));
    if (terms.length) add(terms[terms.length-1]);
  }
  if (poetry) add("Poetry");
  add(artist.replace(creditPrefix,""));
  for (const topic of keywords) add(topic.replace(creditPrefix,""));
  if (/любовь|люблю/i.test(work)) add("ПесняОЛюбви");
  if (/тишин[аыу]|одиночеств/i.test(work)) add("Лирика");
  if (/\b(piano|pianist)\b|фортепиано|рояль/i.test(work)) add(russian?"Фортепиано":"PianoMusic");
  const genre = work.match(/\b(jazz|blues|folk|rock|soul|pop|indie|metal)\b/i);
  if (genre) add(genre[0]+" Music");
  if (/\blove\b/i.test(work)) add("LoveSong");
  if (/\b(night|midnight|moonlight)\b/i.test(work)) add("NightMusic");
  if (/\b(rain|storm)\b/i.test(work)) add("RainyMood");
  const fallback = russian ? [music,"Песня","МузыкальныйКлип"]
    : [music,"MusicVisuals","SongOfTheDay","MusicDiscovery"];
  fallback.forEach(add);
  return [...tags.values()].slice(0,5);
}

export function parseHashtags(input:string) {
  const tags = new Map<string,string>();
  for (const token of input.normalize("NFC").split(/[\s,]+/u).filter(Boolean)) {
    const tag = token.replace(/^#/,"");
    if (!/^[\p{L}\p{N}_][\p{L}\p{M}\p{N}_]*$/u.test(tag))
      return {tags:[...tags.values()], issue:"Separate tags with spaces. Use letters, numbers or underscores."};
    if (!tags.has(tag.toLowerCase())) tags.set(tag.toLowerCase(), "#"+tag);
  }
  const values = [...tags.values()];
  const issue = tags.size>5 ? "Use up to five hashtags." :
    values.map(t=>t.slice(1)).join(",").length>500 ? "Shorten the tags to 500 characters." : "";
  return {tags:values,issue};
}

export function hashtagLine(caption:string, suggestions:string[]) {
  const existing = [...caption.normalize("NFC").matchAll(hashtag)].map(m=>"#"+m[1].toLowerCase());
  const extra = suggestions.filter(t=>!existing.includes(t.toLowerCase())).slice(0,Math.max(0,5-existing.length));
  return extra.join(" ");
}

export function withHashtags(body:string, tags:string[], title="") {
  const line = hashtagLine(title+"\n"+body,tags);
  return [body.trim(),line].filter(Boolean).join("\n\n");
}
