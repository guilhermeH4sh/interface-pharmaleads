import { useEffect, useState } from "react";
import { Settings, Database, Check, Clock, RotateCcw } from "lucide-react";
import { ui } from "../../lib/ui";
import { cn } from "../../lib/utils";
import { savePreferences } from "../../lib/preferences";

import { fetchWhatsAppProgress, type SupabaseSession, type WhatsAppProgress } from "../../lib/backend";

export function ConfigTab({ session }: { session?: SupabaseSession | null }) {
  const [progress, setProgress] = useState<WhatsAppProgress>();
  const [progressError, setProgressError] = useState("");
  const [progressVersion, setProgressVersion] = useState(0);
  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    fetchWhatsAppProgress(session, controller.signal).then(summary => {
      if (!controller.signal.aborted) { setProgress(summary); setProgressError(""); }
    }).catch(() => {
      if (!controller.signal.aborted) setProgressError("Não foi possível atualizar o progresso de WhatsApp.");
    });
    return () => controller.abort();
  }, [session, progressVersion]);
  const [resetDone, setResetDone] = useState(false);

  function resetLocalPreferences() {
    savePreferences({ pageSize: 10 });
    setResetDone(true);
  }

  return (
    <div className="max-w-4xl space-y-6">
      <h2 className={cn(ui.pageTitle, "flex items-center gap-2.5")}><Settings size={24} className="text-brand" />Configurações</h2>
      <section className={cn(ui.card, "p-6")}>
        <div className="flex items-center justify-between gap-4">
          <h3 className={ui.cardTitle}><Database size={18} className="text-brand" />Conexão do banco</h3>
          <span role="status" className="flex items-center gap-2 text-sm font-semibold"><Check size={16} className="text-brand" />Supabase conectado</span>
        </div>
        <p className="mt-3 text-sm text-muted-foreground">A conexão da plataforma é gerenciada automaticamente. Não é necessário reconectar o banco.</p>
      </section>
      <section className={cn(ui.card, "p-6 space-y-4")}>
        <h3 className={ui.cardTitle}><Clock size={18} className="text-brand" />Coleta automática e enriquecimento</h3>
        <div className="border-t border-border pt-4 text-sm text-muted-foreground space-y-2">
          <p>A base é atualizada automaticamente três vezes ao dia (07h, 13h e 19h, horário de Brasília) com dados públicos das 27 UFs.</p>
          <p>O controle de quantidade de leads por página fica diretamente na aba <strong className="text-foreground">Leads</strong>.</p>
        </div>
      </section>
      {session && <section className={cn(ui.card, "p-6 space-y-4")} aria-label="Progresso de WhatsApp">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h3 className={ui.cardTitle}>Verificação de WhatsApp</h3>
          <button type="button" className={cn(ui.btnSecondary, "min-h-11 px-4 text-sm")}
            onClick={() => setProgressVersion(value => value + 1)}>Atualizar progresso</button>
        </div>
        {progress && <dl className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-sm">
          {([
            ["Confirmados", progress.confirmados], ["Leads consultados", progress.consultados],
            ["Sem consulta", progress.sem_consulta], ["Indisponíveis", progress.indisponiveis],
            ["Com consulta inconclusiva", progress.inconclusivos],
          ] as const).map(([label, value]) => <div key={label} className="rounded-xl bg-surface p-3 border border-border">
            <dt className="text-muted-foreground">{label}</dt><dd className="font-bold text-lg">{value.toLocaleString("pt-BR")}</dd>
          </div>)}
        </dl>}
        {progressError ? <p role="alert" className="text-sm text-muted-foreground">{progressError}</p>
          : !progress && <p role="status">Carregando progresso…</p>}
        <p className="text-xs text-muted-foreground">Cada número mantém sua última consulta. Falhas podem ser tentadas novamente após 1 hora,
          negativas após 30 dias e confirmações automáticas após 90 dias. A confirmação manual é preservada.</p>
      </section>}
      <section className={cn(ui.card, "p-6 flex flex-wrap items-center justify-between gap-4")}>
        <div>
          <h3 className={ui.cardTitle}><RotateCcw size={18} className="text-brand" />Preferências locais</h3>
          <p className="mt-1 text-sm text-muted-foreground">Restaura a paginação padrão (10 leads por página) salva neste navegador.</p>
        </div>
        <button type="button" onClick={resetLocalPreferences} className={cn(ui.btnSecondary, "h-10 px-4 text-sm")}>
          {resetDone ? "Preferências restauradas" : "Restaurar padrão"}
        </button>
      </section>
    </div>
  );
}
