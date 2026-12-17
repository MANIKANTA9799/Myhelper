import { useEffect, useState } from "react";
import { KeyRound, Laptop, ShieldCheck } from "lucide-react";
import { Api, ProviderConfig } from "./api";

type Props = {
  api: Api; config: ProviderConfig | null; onSave: (config: ProviderConfig) => void;
  report: (error: unknown) => void;
};

export default function Settings({ api, config, onSave, report }: Props) {
  const [provider, setProvider] = useState<ProviderConfig["provider"]>(config?.provider ?? "ollama");
  const [model, setModel] = useState(config?.model ?? "");
  const [url, setUrl] = useState(config?.local_url ?? "http://127.0.0.1:11434");
  const [network, setNetwork] = useState(config?.external_network_enabled ?? false);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (config) {
      setProvider(config.provider); setModel(config.model); setUrl(config.local_url);
      setNetwork(config.external_network_enabled);
    }
  }, [config]);
  async function save() {
    setBusy(true); setNotice("");
    try {
      const result = await api.request<ProviderConfig>("/llm/config", "PUT", {
        provider, model: model.trim(), local_url: url, external_network_enabled: network,
      });
      onSave(result); setNotice("Provider settings saved.");
    } catch (error) { report(error); } finally { setBusy(false); }
  }
  async function credential(remove = false) {
    setBusy(true); setNotice("");
    try {
      await api.request("/llm/credentials/openai", remove ? "DELETE" : "PUT", remove ? undefined : { api_key: key });
      setKey(""); setNotice(remove ? "Stored key removed." : "Key saved to the OS credential store.");
    } catch (error) { report(error); } finally { setBusy(false); }
  }
  return <section className="settings-page">
    <div className="section-kicker"><ShieldCheck size={15} /> WORKSPACE SETTINGS</div>
    <h1>Model provider</h1>
    <p className="muted">Choose where inference runs and manage your credentials.</p>
    <div className="settings-card">
      <label className="field-label">Provider</label>
      <div className="provider-options">
        {(["ollama", "openai"] as const).map(p => <button key={p} type="button"
          className={"provider-option " + (provider === p ? "selected" : "")} onClick={() => {
            setProvider(p); setModel(config?.provider === p ? config.model : ""); setNotice("");
            if (p === "ollama") setNetwork(false);
          }}>
          {p === "ollama" ? <Laptop size={20} /> : <ShieldCheck size={20} />}
          <span><strong>{p === "ollama" ? "Ollama" : "OpenAI"}</strong>
            <small>{p === "ollama" ? "Local runtime" : "Cloud API"}</small></span>
        </button>)}
      </div>
      <label className="field-label" htmlFor="model">Model name</label>
      <input id="model" value={model} onChange={e => setModel(e.target.value)}
        placeholder={provider === "ollama" ? "Name of an installed Ollama model" : "OpenAI model name"} />
      {provider === "ollama" ? <>
        <label className="field-label" htmlFor="url">Ollama address</label>
        <input id="url" value={url} onChange={e => setUrl(e.target.value)} />
        <p className="field-hint">Use a loopback address. Disable Ollama cloud features for local only inference.</p>
      </> : <>
        <label className="check-row"><input type="checkbox" checked={network} onChange={e => setNetwork(e.target.checked)} />
          <span>Enable external provider requests</span></label>
        <p className="field-hint">Each cloud request also requires consent after reviewing its content.</p>
        <div className="key-section">
          <label className="field-label" htmlFor="key"><KeyRound size={15} /> OpenAI API key</label>
          <input id="key" type="password" autoComplete="off" value={key} onChange={e => setKey(e.target.value)}
            placeholder="Enter a key to store in your OS credential store" />
          <div className="button-row">
            <button className="secondary" disabled={!key || busy} onClick={() => credential()}>Store key</button>
            <button className="text-button" disabled={busy} onClick={() => credential(true)}>Remove stored key</button>
          </div>
        </div>
      </>}
      <div className="button-row"><button className="primary" disabled={!model.trim() || busy} onClick={save}>Save settings</button>
        {notice && <span className="success-text">{notice}</span>}</div>
    </div>
  </section>;
}
