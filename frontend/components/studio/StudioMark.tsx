import { AudioLines } from "lucide-react";

export default function StudioMark() {
  return <span aria-hidden="true" className="relative grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-accent text-[#21180d]">
    <AudioLines className="h-5 w-5" strokeWidth={2.6} />
  </span>;
}
