"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, CheckCircle2, ChevronRight, KeyRound, Loader2, LockKeyhole, RefreshCw, Upload, Youtube } from "lucide-react";
import StudioMark from "@/components/studio/StudioMark";
import SunoConnection from "@/components/studio/SunoConnection";
import ZernioAccounts from "@/components/studio/ZernioAccounts";
import { useConfirm } from "@/components/ConfirmDialog";
import { api, type ConnectionState, type KeyProvider } from "@/lib/api";

const providers = {
  zernio: { name: "Zernio", use: "Publish full videos and short clips to TikTok and Instagram", url: "https://zernio.com/dashboard/api-keys" },
  openrouter: { name: "OpenRouter", use: "Scene planning, prompt help, stills and video", url: "https://openrouter.ai/settings/keys" },
  fal: { name: "fal", use: "Transcription, audio sync and video generation", url: "https://fal.ai/dashboard/keys" },
};

function useSave() {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function run(action: () => Promise<void>, success: string) {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
      await Promise.all(["connections", "provider-keys", "preflight", "models", "zernio"].map(key =>
        qc.invalidateQueries({ queryKey: [key] })));
      setNotice(success);
    } catch (e) {
      setError((e as Error).message);
    } finally { setBusy(false); }
  }
  return { busy, run, feedback: error ? <p role="alert" className="text-xs text-red-300">{error}</p>
    : notice ? <p role="status" className="text-xs text-emerald-300">{notice}</p> : null };
}

function TikTokPause({paused}:{paused:boolean}) {
  const {busy, run, feedback} = useSave();
  return <div className="space-y-2 border-t border-white/10 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h3 className="text-sm font-medium">TikTok publishing · {paused?"Paused":"Enabled"}</h3>
        <p className="mt-1 text-xs text-zinc-400">Applies to all projects and the playlist library on this computer.</p></div>
      <button className="studio-button" disabled={busy} onClick={()=>run(()=>api.social.pauseTikTok(!paused),
        paused?"TikTok is available for new posts.":"TikTok publishing paused.")}>
        {paused?"Resume TikTok":"Pause TikTok"}</button>
    </div>
    {feedback}
  </div>;
}

function Status({ ready, label }: { ready: boolean; label: string }) {
  return <span className={"inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs " +
    (ready ? "bg-emerald-400/10 text-emerald-300" : "bg-white/5 text-zinc-400")}>
    {ready && <CheckCircle2 size={13} />}{label}
  </span>;
}

function ChatGPTRow({ state }: { state: ConnectionState["chatgpt"] }) {
  const { busy, run, feedback } = useSave();
  const { connected, installed, models, checked_at } = state;
  return <article className="studio-panel space-y-3 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2.5">
        <h3 className="font-semibold">ChatGPT</h3>
        <Status ready={connected && installed} label={!installed ? "Codex CLI required" : connected ? "Connected via Codex" : "Not connected"} />
      </div>
      <div className="flex gap-2">
        {connected && <button className="studio-button" disabled={busy} onClick={() =>
          run(api.connections.disconnectChatGPT, "Disconnected from Studio. Codex stays signed in.")}>Disconnect</button>}
        <button className={connected ? "studio-button" : "studio-primary"} disabled={busy || !installed}
          onClick={() => run(api.connections.connectChatGPT, "Models refreshed. Choose an assistant or image model in your project.")}>
          {busy && <Loader2 className="animate-spin" size={14}/>}
          {connected ? "Refresh models" : "Connect ChatGPT"}
        </button>
      </div>
    </div>
    <p className="text-[13px] leading-5 text-zinc-300">Use your local Codex sign-in for planning, writing, portraits and stills.
      Each request sends the relevant brief and any guides to ChatGPT in a fresh session. Your plan limits apply.</p>
    {connected && <details className="text-xs text-zinc-400">
      <summary className="cursor-pointer hover:text-white">{models.length} text models · ChatGPT Images{checked_at && " · Checked " + new Date(checked_at).toLocaleString()}</summary>
      <p className="mt-2 leading-5">{models.join(" · ")}</p>
      <p className="mt-2">Set reasoning in the assistant picker. Choose ChatGPT Images separately under Defaults or for a single portrait, still or reference. Studio excludes plan usage from USD totals.</p>
    </details>}
    {(!connected || !installed) && <p className="text-xs leading-5 text-zinc-400">
      {!installed && <><a className="text-accent hover:underline" href="https://developers.openai.com/codex/cli/" target="_blank" rel="noreferrer">Install Codex CLI</a> and restart Studio. </>}
      If needed, run <code className="text-zinc-200">codex login</code> in a terminal and select Sign in with ChatGPT. No API key needed.
    </p>}
    {feedback}
  </article>;
}

function KeyRow({ id, state }: { id: KeyProvider; state: ConnectionState["providers"][KeyProvider] }) {
  const confirm = useConfirm();
  const field = useRef<HTMLInputElement>(null);
  const [editing, setEditing] = useState(false);
  const { busy, run, feedback } = useSave();
  const { name, use, url } = providers[id];
  const { source, fallback } = state;
  const isSaved = source === "local" || source === "unreadable";
  const missing = source === "missing";
  return <article className="space-y-3 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <div className="flex flex-wrap items-center gap-2.5">
          <h3 className="font-semibold">{name}</h3>
          <Status ready={source === "local" || source === "environment"}
            label={{ environment: "From environment", local: "Saved locally", missing: "No key", unreadable: "Cannot read key" }[source]} />
        </div>
        <p className="mt-1 text-[13px] text-zinc-400">{use}</p>
      </div>
      {!editing && !missing && <div className="flex gap-2">
        {isSaved && <button className="studio-button" disabled={busy} onClick={async () => {
          if (await confirm({ title: "Remove the saved " + name + " key?",
            message: fallback ? "Studio will use the key from your environment again." : "This removes the local copy. You can add a new key at any time.",
            confirmLabel: "Remove key", destructive: true })) {
            await run(() => api.connections.remove(id), "Saved key removed.");
          }
        }}>Remove</button>}
        <button className="studio-button" disabled={busy} onClick={() => setEditing(true)}>
          {source === "environment" ? "Use another key" : "Replace key"}
        </button>
      </div>}
    </div>
    {(editing || missing) && <form className="space-y-2" onSubmit={async e => {
      e.preventDefault();
      const key = field.current?.value.trim();
      if (!key || busy) return;
      await run(async () => {
        await api.connections.save(id, key);
        if (field.current) field.current.value = "";
        setEditing(false);
      }, "Key saved for new requests.");
    }}>
      <div className="flex flex-wrap items-center gap-2">
        <input ref={field} type="password" className="studio-input flex-1 !min-w-40" required minLength={8} maxLength={1024}
          autoComplete="new-password" spellCheck={false} aria-label={name + " API key"} placeholder={"Paste " + name + " API key"} />
        <button type="submit" className="studio-primary" disabled={busy}>Save key</button>
        {!missing && <button className="studio-button" type="button" disabled={busy} onClick={() => setEditing(false)}>Cancel</button>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <a className="inline-flex items-center gap-1 text-accent hover:underline" href={url} target="_blank" rel="noreferrer">Get a key <ArrowUpRight size={13}/></a>
        {fallback && <span className="text-zinc-400">This overrides the environment key until removed.</span>}
      </div>
    </form>}
    {feedback}
  </article>;
}

const oauthResults: Record<string, string> = {
  cancelled: "Sign-in cancelled. No channel was changed.",
  failed: "Google sign-in failed. Check your Desktop client and sign in with the account that created it.",
  permissions: "Google did not grant all requested permissions. Your previous connection stays in place.",
  channel: "Could not read the selected channel. Check YouTube Data API v3 and choose an account with a YouTube channel.",
};

function YouTubeRow({ state }: { state: ConnectionState["youtube"] }) {
  const confirm = useConfirm();
  const file = useRef<HTMLInputElement>(null);
  const { busy, run, feedback } = useSave();
  const [result, setResult] = useState("");
  const [manual, setManual] = useState(false);
  useEffect(() => {
    const url = new URL(window.location.href);
    const outcome = url.searchParams.get("youtube");
    if (outcome) {
      setResult(Object.hasOwn(oauthResults, outcome) ? oauthResults[outcome] : "");
      url.searchParams.delete("youtube");
      window.history.replaceState(window.history.state, "", url);
    }
  }, []);
  const { configured, channel, issue, switch_pending: switching } = state;
  const connected = !!channel && !issue;
  async function importClient(read: () => Promise<string>) {
    if (busy) return;
    if (configured && !await confirm({
      title: "Change desktop client?",
      message: channel ? "Your existing connection will stay active until you sign in with the new client." : "This replaces the local client for YouTube sign-in.",
      confirmLabel: "Import client",
    })) return;
    setResult("");
    await run(async () => {
      await api.connections.importDesktop(await read(), !!channel);
      setManual(false);
    }, "Desktop client saved.");
  }
  async function remove(client: boolean) {
    const ok = await confirm({
      title: client ? "Forget the Google desktop client?" : "Disconnect this YouTube channel?",
      message: "This clears local access" + (client ? " and removes the imported client" : "") + ". Uploaded videos and your Google Cloud project stay intact.",
      confirmLabel: client ? "Forget client" : "Disconnect", destructive: true,
    });
    if (ok) {
      setResult("");
      await run(client ? api.connections.forgetDesktop : api.connections.disconnect, "Local connection removed.");
    }
  }
  return <article id="youtube" className="studio-panel space-y-4 p-5">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex flex-wrap items-center gap-2.5">
        <Youtube size={20} className="text-red-400" /><h3 className="font-semibold">YouTube</h3>
        <Status ready={connected} label={connected ? "Connected" : issue ? "Needs attention" : configured ? "Ready to connect" : "Not connected"} />
      </div>
      {channel && <button disabled={busy} className="studio-button" onClick={() => remove(false)}>Disconnect</button>}
    </div>
    {channel && <a className="inline-flex items-center gap-1.5 font-medium text-accent hover:underline" target="_blank" rel="noreferrer"
      href={"https://www.youtube.com/channel/" + encodeURIComponent(channel.id)}>{channel.name}<ArrowUpRight size={14}/></a>}
    {issue && <p role="alert" className="text-sm text-amber-300">{issue}</p>}
    {result && <p role="alert" className="text-sm text-amber-300">{result}</p>}
    {switching && <p className="text-sm text-amber-200">A new desktop client is ready. Your current connection stays in place until Google confirms the switch.</p>}
    {configured && (!connected || switching) && <div className="flex flex-wrap items-center gap-4">
      <p className="min-w-56 flex-1 text-[13px] leading-5 text-zinc-400">Google will ask for read access to identify your channel and permission to upload. You confirm each video in Social Media.</p>
      <button disabled={busy} className="studio-primary" onClick={() => {
        setResult("");
        void run(async () => {
          const { url } = await api.connections.connect();
          window.location.assign(url);
        }, "");
      }}>{busy && <Loader2 className="animate-spin" size={14}/>} {switching ? "Sign in to switch" : channel ? "Reconnect YouTube" : "Connect to YouTube"}</button>
      {switching && <button className="studio-button" disabled={busy} onClick={() => run(api.connections.cancelSwitch, "Kept your previous client.")}>Cancel switch</button>}
    </div>}
    {connected && <p className="text-[13px] text-zinc-400">Open Social Media → YouTube to review visibility and confirm each upload.</p>}
    {connected && !switching && <div className="flex flex-wrap items-center gap-3 border-t border-white/10 pt-3">
      <div className="min-w-56 flex-1 text-[13px] text-zinc-400">
        <p className="mb-1 font-medium text-zinc-200">Playlists · {state.playlist_access ? "Enabled" : "Optional"}</p>
        {state.playlist_access
          ? "Choose a playlist in Social Media. Public uploads preselect AI Music videos when your channel has exactly one playlist with that name."
          : "Google requires broader YouTube editing access to add uploads to playlists. Studio uses it only for the playlist you confirm in Social Media. Sign in again with the same channel to enable it."}
      </div>
      {!state.playlist_access && <button className="studio-button" disabled={busy} onClick={() => {
        setResult("");
        void run(async () => {
          const { url } = await api.connections.connect(true);
          window.location.assign(url);
        }, "");
      }}>Enable playlists</button>}
    </div>}
    {!configured && <p className="text-[13px] text-zinc-400">To connect a channel, import your own Google Desktop app credentials. Each Studio user sets this up once on their computer.</p>}
    {feedback}
    <details key={String(configured)} open={!configured} className="border-t border-white/10 pt-3">
      <summary className="flex cursor-pointer items-center justify-between gap-2 text-[13px] text-zinc-300">
        {configured ? "Google desktop client · Saved locally" : "Set up your Google desktop client"}<ChevronRight size={15} className="[[open]>&]:rotate-90" />
      </summary>
      <ol className="ml-4 mt-3 list-decimal space-y-1.5 text-[13px] leading-5 text-zinc-400">
        <li>For one Google account, use <a className="text-accent hover:underline" href="https://console.cloud.google.com/auth/overview/personal" target="_blank" rel="noreferrer">Personal mode</a> and choose <strong>Desktop app</strong>. Only the account that creates this client can connect. Existing External projects need a new project for Personal mode.</li>
        <li>Download the client JSON and enable <a className="text-accent hover:underline" href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noreferrer">YouTube Data API v3</a> in the same project.</li>
        <li>Import the JSON or enter the client ID and secret directly. Sign in with the account that created the client. A Desktop client in Testing needs a listed test account and a new sign-in every seven days.</li>
      </ol>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input type="file" accept=".json,application/json" className="hidden" ref={file} aria-label="Google Desktop client JSON"
          onChange={async event => {
            const selected = event.target.files?.[0];
            event.target.value = "";
            if (!selected) return;
            await importClient(async () => {
              if (selected.size > 32768) throw new Error("Choose a Desktop client JSON file under 32 KB.");
              return selected.text();
            });
          }} />
        <button disabled={busy} className="studio-button" onClick={() => file.current?.click()}><Upload size={14}/>{configured ? "Replace JSON" : "Import desktop JSON"}</button>
        <button disabled={busy} className="studio-button" aria-expanded={manual} onClick={() => setManual(!manual)}>{manual ? "Cancel entry" : "Enter client details"}</button>
        {(configured || issue) && <button disabled={busy} className="studio-button" onClick={() => remove(true)}>Forget client</button>}
        {channel && <a href="https://myaccount.google.com/connections" className="text-xs text-accent" target="_blank" rel="noreferrer">Manage access at Google ↗</a>}
      </div>
      {manual && <form className="mt-3 space-y-3" autoComplete="off" onSubmit={async e => {
        e.preventDefault();
        const form = e.currentTarget;
        await importClient(async () => {
          const fields = new FormData(form);
          const installed = {
            client_id: String(fields.get("client_id")).trim(),
            client_secret: String(fields.get("client_secret")).trim(),
          };
          form.reset();
          return JSON.stringify({ installed });
        });
      }}>
        <p className="text-xs text-zinc-400">Use the ID and secret shown when Google creates your Desktop app.</p>
        <label className="block"><span className="studio-label">Desktop client ID</span>
          <input className="studio-input" name="client_id" required maxLength={300} spellCheck={false} autoComplete="off" />
        </label>
        <label className="block"><span className="studio-label">Desktop client secret</span>
          <input className="studio-input" name="client_secret" type="password" autoComplete="new-password" required maxLength={1024} />
        </label>
        <button disabled={busy} className="studio-primary" type="submit">Save desktop client</button>
      </form>}
    </details>
  </article>;
}

export default function ConnectionsPage() {
  const { data, isFetching, error, refetch } = useQuery({ queryKey: ["connections"], queryFn: api.connections.status, staleTime: 0 });
  const ready = !!data;
  useEffect(() => {
    // The browser may have tried to jump to this section before the accounts loaded.
    if (ready && window.location.hash) document.getElementById(window.location.hash.slice(1))?.scrollIntoView();
  }, [ready]);
  return <div className="min-h-screen">
    <header className="border-b border-white/10 bg-surface-1">
      <div className="workspace flex min-h-16 items-center gap-3 text-sm">
        <Link href="/projects" className="flex items-center gap-2.5 text-zinc-300 hover:text-white"><StudioMark />Projects</Link>
        <ChevronRight className="text-zinc-600" size={15} />Connections
      </div>
    </header>
    <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
      <div className="mb-7 flex flex-wrap items-center justify-between gap-3">
        <div><h1 className="text-2xl font-semibold tracking-tight">Connections</h1>
          <p className="mt-1 text-sm text-zinc-400">Use these services across all projects on this computer.</p></div>
        <button className="studio-button" disabled={isFetching} onClick={() => refetch()}><RefreshCw size={14} className={isFetching ? "animate-spin" : ""}/>Refresh</button>
      </div>
      {error && <p className="mb-4 text-sm text-amber-300" role="alert">Could not refresh connections. {error.message}</p>}
      {!data && isFetching && <p role="status" className="text-sm text-zinc-400">Checking connections…</p>}
      {data && <>
        <h2 className="studio-kicker mb-3">Local sign-in</h2>
        {data.chatgpt ? <ChatGPTRow state={data.chatgpt} /> :
          <p role="status" className="text-sm text-zinc-400">Refresh after restarting Studio to load the ChatGPT connection.</p>}
        <SunoConnection/>
        <h2 className="studio-kicker mb-3 mt-7 flex items-center gap-2"><KeyRound size={14}/>Generation keys</h2>
        <section className="studio-panel divide-y divide-white/10">
          {(["openrouter", "fal"] as const).map(id => <KeyRow key={id} id={id} state={data.providers[id]} />)}
        </section>
        <p className="mt-2 text-xs text-zinc-400">Status shows which key Studio will use. Saving a key makes no paid requests.</p>
        <h2 className="studio-kicker mb-3 mt-7">Publishing</h2>
        <YouTubeRow state={data.youtube} />
        {data.providers.zernio && <section id="zernio" className="studio-panel mt-3 scroll-mt-24">
          <KeyRow id="zernio" state={data.providers.zernio}/>
          <TikTokPause paused={!!data.tiktok_paused}/>
          <div className="border-t border-white/10 p-5"><ZernioAccounts source={data.providers.zernio.source}/></div>
        </section>}
        <div className="mt-5 flex gap-2 text-xs leading-5 text-zinc-400"><LockKeyhole size={15} className="mt-0.5 shrink-0" />
          <p>{data.storage === "windows" ? "Windows encrypts saved credentials for your Windows account." : "Saved credentials use private files in your user configuration folder, without encryption."} Keys and Google tokens stay outside the repository and exported videos.</p>
        </div>
      </>}
    </main>
  </div>;
}
