"use client";
import {allowedInteractions, defaultInteractions, tiktokVisibility, type Limits, type Network} from "@/lib/social";
import type {Format} from "@/lib/release";

export const initialControls = {
  privacy: "", feed: {full:true, short:false}, ai: true, promotion: false, own: false, paid: false,
  interaction: defaultInteractions,
};
export type Controls = typeof initialControls;

export function promotionType({promotion, paid, own}: Controls) {
  return !promotion ? "none" : paid && own ? "both" : paid ? "brand_content" : "brand_organic";
}

type Props = {
  platform: Network; value: Controls; info?: Limits; onChange: (v: Controls) => void; hideConsent?: boolean;
  formats: readonly Format[];
};

function Audience({value,info,onChange}:Pick<Props,"value"|"info"|"onChange">) {
  const {privacy, paid} = value;
  const visibility = tiktokVisibility(info,privacy);
  return <label className="block"><span className="studio-label">TikTok visibility</span>
        <select value={visibility?.value ?? ""} disabled={!info?.privacy.length || (info.privacy.length===1 && !!visibility)}
          className="studio-input" onChange={e => onChange({...value,privacy:e.target.value})}>
          <option value="" disabled>Choose who can watch</option>
          {info?.privacy.map(v => <option key={v.value} value={v.value} disabled={paid && v.value === "SELF_ONLY"}>{v.value==="PUBLIC_TO_EVERYONE"?"Public":v.label}</option>)}
        </select>
      </label>;
}

export function TikTokConsent({paid}: {paid:boolean}) {
  return <p className="text-xs leading-5 text-zinc-400">By posting, you agree to TikTok’s {paid && <><a target="_blank" rel="noreferrer" className="underline" href="https://www.tiktok.com/legal/page/global/bc-policy/en">Branded Content Policy</a> and </>}
        <a target="_blank" rel="noreferrer" className="underline" href="https://www.tiktok.com/legal/page/global/music-usage-confirmation/en">Music Usage Confirmation</a>.</p>;
}

const interactionKeys = ["comments", "duet", "stitch"] as const;
const labels = {comments:"Comments", duet:"Duet", stitch:"Stitch"};

export function PostControls({platform, formats, value, info, onChange, hideConsent}: Props) {
  const {privacy, feed, ai, promotion, own, paid, interaction} = value;
  const checked = allowedInteractions(info, interaction);
  const aiLabel = <label className="flex items-center gap-2"><input type="checkbox" checked={ai}
    onChange={e=>onChange({...value,ai:e.target.checked})}/>Label as AI-generated</label>;
  return <>
    {platform==="tiktok" ? <>
      <Audience value={value} info={info} onChange={onChange}/>
      <div className="flex flex-wrap items-center gap-4 text-xs">
        {interactionKeys.map(key => <label key={key} className="flex items-center gap-2 has-[:disabled]:opacity-50">
          <input type="checkbox" checked={checked[key]} disabled={!info?.[key]}
            onChange={e => onChange({...value,interaction:{...interaction,[key]:e.target.checked}})}/>{labels[key]}</label>)}
      </div>
      {aiLabel}
      <label className="flex items-center gap-2"><input type="checkbox" checked={promotion} onChange={e => {onChange({...value, promotion:e.target.checked, own:false, paid:false});}}/>Promotes a brand, product or service</label>
      {promotion && <div className="space-y-2 pl-5 text-xs">
        <label className="flex items-center gap-2"><input type="checkbox" checked={own} onChange={e => onChange({...value,own:e.target.checked})}/>Your brand · Promotional content</label>
        <label className="flex items-center gap-2"><input type="checkbox" checked={paid} disabled={privacy==="SELF_ONLY"} onChange={e => onChange({...value,paid:e.target.checked})}/>Branded content · Paid partnership</label>
        {(privacy === "SELF_ONLY" || paid) && <p className="text-zinc-400">Paid partnerships can’t use Only me.</p>}
      </div>}
      {!hideConsent && <TikTokConsent paid={paid}/>}
    </> : <>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {formats.map(format=><label key={format} className="flex items-center gap-2">
          <input type="checkbox" checked={feed[format]}
            onChange={e=>onChange({...value,feed:{...feed,[format]:e.target.checked}})}/>
          {format==="full" ? "Share full video to feed" : "Share Short to feed"}
        </label>)}
      </div>
      {aiLabel}
    </>}
  </>;
}
