import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MotionConfig } from "motion/react";
import { Sidebar, type NavTab } from "./components/layout/Sidebar";
import type { ToastMessage } from "./components/ui/toast";
import { Topbar } from "./components/layout/Topbar";
import { LeadsView } from "./components/leads/LeadsView";
import { LeadDetailsModal } from "./components/leads/LeadDetailsModal";
import { CrmTab } from "./components/crm/CrmTab";
import { LoginPage } from "./components/auth/LoginPage";
import { ConfigTab } from "./components/config/ConfigTab";
import { RelatoriosTab } from "./components/relatorios/RelatoriosTab";
import { RemoteReports } from "./components/relatorios/RemoteReports";
import { HelpModal } from "./components/help/HelpModal";
import { useTheme } from "./lib/theme";
import { downloadLeadsCsv } from "./lib/csv";
import type { Lead } from "./lib/crm";
import {
  AccessError,
  authenticateSupabase,
  clearSupabaseSession,
  computeSummaryFromItems,
  fetchLocalAllLeads,
  fetchSupabaseAllLeads,
  fetchCrmCandidates,
  addRemoteLeadsToCrm,
  mapRawLeadsToItems,
  savedSupabaseSession,
  verifyPlatformSession,
  setLeadCrmMembershipOverride,
  setLeadStatusOverride,
  updateSupabaseCrmLead,
  type DataSourceMode,
  type SupabaseSession,
} from "./lib/backend";
import type { LeadItem, LeadStatus } from "./lib/mock-leads";

export function App() {
  const [session, setSession] = useState<SupabaseSession | null>(savedSupabaseSession);
  const [checking, setChecking] = useState(() => Boolean(savedSupabaseSession()));
  const [message, setMessage] = useState("");
  const [retry, setRetry] = useState(0);
  const [validationError, setValidationError] = useState("");
  const [verified, setVerified] = useState(false);

  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    verifyPlatformSession(session).then(active => {
      if (cancelled) return;
      setSession(active); setVerified(true); setChecking(false); setValidationError("");
    }).catch(cause => {
      if (cancelled) return;
      setChecking(false);
      if (cause instanceof AccessError) {
        clearSupabaseSession(); setSession(null); setVerified(false);
        setMessage("Sua sessão expirou. Entre novamente na plataforma.");
      } else {
        setValidationError("Não foi possível validar o acesso. Verifique sua conexão e tente novamente.");
      }
    });
    return () => { cancelled = true; };
  }, [session, retry]);

  const signOut = useCallback(() => {
    clearSupabaseSession(); setSession(null); setVerified(false); setChecking(false);
    setValidationError(""); setMessage("");
  }, []);
  if (checking || (session && !verified)) return (
    <main className="min-h-dvh bg-background text-foreground flex flex-col items-center justify-center gap-4 p-6">
      <p role="status">{validationError || "Validando seu acesso..."}</p>
      {validationError && <button className="text-brand underline" onClick={() => { setValidationError(""); setChecking(true); setRetry(value => value + 1); }}>Tentar novamente</button>}
    </main>
  );
  if (!session) return <LoginPage message={message} onSignIn={async (email, password) => {
    const active = await authenticateSupabase("password", { email, password });
    setMessage(""); setSession(active); setVerified(true);
  }} />;
  return <PlatformDashboard initialSession={session} onSignOut={signOut} />;
}

export function PlatformDashboard({ initialSession, onSignOut }: { initialSession: SupabaseSession; onSignOut: () => void }) {
  const { theme, toggleTheme } = useTheme();
  const tabFromPath = (): NavTab => {
    const path = window.location.pathname.split("/")[1];
    return ["crm", "config", "relatorios"].includes(path) ? path as NavTab : "leads";
  };
  const [activeTab, setActiveTab] = useState<NavTab>(tabFromPath);
  const [crmFilter, setCrmFilter] = useState(() => new URLSearchParams(window.location.search).get("status") ?? "");
  const [homeVersion, setHomeVersion] = useState(0);
  const leadsUrl = useRef("/leads");
  const navigate = (tab: NavTab, status = "", home = false) => {
    if (activeTab === "leads") leadsUrl.current = "/leads" + window.location.search;
    if (home) {
      leadsUrl.current = "/leads";
      setHomeVersion(version => version + 1);
    }
    const target = home ? "/" : tab === "leads" ? leadsUrl.current
      : `/${tab}${status ? "?" + new URLSearchParams({ status }) : ""}`;
    window.history.pushState(null, "", target);
    setCrmFilter(status);
    setActiveTab(tab);
  };
  useEffect(() => {
    const restore = () => {
      setActiveTab(tabFromPath());
      setCrmFilter(new URLSearchParams(window.location.search).get("status") ?? "");
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  useEffect(() => {
    if (/^\/prospeccao\/?$/.test(window.location.pathname)) {
      window.history.replaceState(null, "", "/leads" + window.location.search + window.location.hash);
    }
  }, []);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isHelpOpen, setIsHelpOpen] = useState(false);


  // Sessão Supabase e modo de fonte de dados
  const [supabaseSession, setSupabaseSession] = useState<SupabaseSession | null>(
    initialSession
  );
  const [dataSourceMode] = useState<DataSourceMode>("supabase");

  // Dados reais carregados (SQLite Local ou Supabase Online)
  const [rawLocalRows, setRawLocalRows] = useState<Lead[]>([]);
  const [rawSupabaseRows, setRawSupabaseRows] = useState<Lead[]>([]);
  const [isLoadingReal, setIsLoadingReal] = useState(false);
  const [realError, setRealError] = useState("");
  const [overrideVersion, setOverrideVersion] = useState(0);
  const [optimisticUpdatedAt, setOptimisticUpdatedAt] = useState<Record<string, number>>({});
  const [crmToast, setCrmToast] = useState<ToastMessage | null>(null);

  const [selectedCrmLead, setSelectedCrmLead] = useState<LeadItem | null>(null);
  const lastSupabaseLoad = useRef(0);
  const supabaseLoadInProgress = useRef(false);
  const rawSupabaseRowsRef = useRef<Lead[]>([]);
  const selectedCrmLeadRef = useRef<LeadItem | null>(null);
  const statusMutationSeqRef = useRef<Map<string, number>>(new Map());
  const confirmedRowSnapshotRef = useRef<Map<string, Lead | undefined>>(new Map());

  useEffect(() => {
    rawSupabaseRowsRef.current = rawSupabaseRows;
  }, [rawSupabaseRows]);

  useEffect(() => {
    selectedCrmLeadRef.current = selectedCrmLead;
  }, [selectedCrmLead]);

  // Carrega todos os leads do SQLite Local
  const loadLocalLeads = useCallback(async () => {
    setIsLoadingReal(true);
    setRealError("");
    try {
      const rows = await fetchLocalAllLeads();
      setRawLocalRows(rows);
    } catch (err) {
      setRealError(
        err instanceof Error
          ? err.message
          : "Não foi possível conectar à API local (execute python -m pharmaleads.api)."
      );
    } finally {
      setIsLoadingReal(false);
    }
  }, []);

  // O Kanban precisa apenas dos contatos incluídos no CRM.
  const loadSupabaseLeads = useCallback(
    async (sessionOverride?: SupabaseSession | null) => {
      const currentSession = sessionOverride ?? supabaseSession;
      if (!currentSession) return;
      if (supabaseLoadInProgress.current) return;
      supabaseLoadInProgress.current = true;
      setIsLoadingReal(true);
      setRealError("");
      try {
        const res = await fetchSupabaseAllLeads(currentSession, { crmOnly: true });
        setSupabaseSession(res.session);
        setRawSupabaseRows(res.rows);
        lastSupabaseLoad.current = Date.now();
      } catch (err) {
        setRealError(
          err instanceof Error ? err.message : "Falha ao consultar public.pharmaleads no Supabase."
        );
        if (err instanceof AccessError) {
          clearSupabaseSession();
          setSupabaseSession(null);
          onSignOut();
        }
      } finally {
        supabaseLoadInProgress.current = false;
        setIsLoadingReal(false);
      }
    },
    [supabaseSession, onSignOut]
  );

  // Dispara carregamento quando o modo muda para local ou supabase
  useEffect(() => {
    let cancelled = false;
    queueMicrotask(() => {
      if (cancelled) return;
      if (dataSourceMode === "local") {
        void loadLocalLeads();
      } else if (dataSourceMode === "supabase" && supabaseSession && activeTab === "crm" && Date.now() - lastSupabaseLoad.current > 60_000) {
        void loadSupabaseLeads(supabaseSession);
      }
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dataSourceMode, Boolean(supabaseSession), activeTab]);

  const handleRefreshActiveData = useCallback(async () => {
    if (dataSourceMode === "local") {
      await loadLocalLeads();
    } else if (dataSourceMode === "supabase" && supabaseSession) {
      if (activeTab === "leads" || activeTab === "relatorios") {
        setOverrideVersion(v => v + 1);
        return;
      }
      await loadSupabaseLeads(supabaseSession);
    }
  }, [activeTab, dataSourceMode, supabaseSession, loadLocalLeads, loadSupabaseLeads]);

  // Mapeia os leads brutos da fonte ativa aplicando overrides locais e timestamps otimistas
  const realLeads = useMemo(() => {
    void overrideVersion; // Recomputa quando há mudança de status ou exclusão local
    const base =
      dataSourceMode === "local"
        ? mapRawLeadsToItems(rawLocalRows)
        : dataSourceMode === "supabase"
          ? mapRawLeadsToItems(rawSupabaseRows)
          : [];
    if (!Object.keys(optimisticUpdatedAt).length) return base;
    return base.map((item) =>
      optimisticUpdatedAt[item.id]
        ? { ...item, updatedAt: optimisticUpdatedAt[item.id] }
        : item
    );
  }, [dataSourceMode, rawLocalRows, rawSupabaseRows, overrideVersion, optimisticUpdatedAt]);

  const leadsOutsideCrm = useMemo(() => realLeads.filter(lead => !lead.crmIncluded && lead.status === "Não contatado"), [realLeads]);
  const activeLeadsForCrm = useMemo(
    () => realLeads.filter((lead) => lead.crmIncluded || lead.status !== "Não contatado"),
    [realLeads]
  );
  const activeSummaryForReports = useMemo(
    () => computeSummaryFromItems(realLeads),
    [realLeads]
  );

  const searchCrmCandidates = useCallback(async (query: string, signal: AbortSignal) => {
    if (!supabaseSession) return [];
    try { return await fetchCrmCandidates(supabaseSession, query, signal); }
    catch (error) {
      if (error instanceof AccessError) onSignOut();
      throw error;
    }
  }, [supabaseSession, onSignOut]);

  const handleCrmStatusChange = useCallback(
    async (id: string, newStatus: LeadStatus): Promise<boolean> => {
      const included = newStatus !== "Não contatado";
      if (dataSourceMode === "supabase") {
        if (!supabaseSession) {
          const msg = "Entre no Supabase para salvar o status do CRM.";
          setRealError(msg);
          setCrmToast({ id: Date.now(), message: msg });
          return false;
        }

        const nextSeq = (statusMutationSeqRef.current.get(id) ?? 0) + 1;
        statusMutationSeqRef.current.set(id, nextSeq);

        // Guarda snapshot confirmado antes da primeira mutação em voo deste card
        if (!confirmedRowSnapshotRef.current.has(id)) {
          confirmedRowSnapshotRef.current.set(
            id,
            rawSupabaseRowsRef.current.find((row) => row.chave === id)
          );
        }

        const prevSelected =
          selectedCrmLeadRef.current?.id === id ? selectedCrmLeadRef.current : null;
        const moveTimestamp = Date.now();

        // 1. Atualização Otimista IMEDIATA (antes de qualquer chamada de rede)
        setRawSupabaseRows((rows) =>
          rows.map((row) =>
            row.chave === id
              ? { ...row, crm_status: newStatus, crm_included: included }
              : row
          )
        );
        setOptimisticUpdatedAt((prev) => ({ ...prev, [id]: moveTimestamp }));
        if (prevSelected) {
          setSelectedCrmLead(
            included ? { ...prevSelected, status: newStatus, crmIncluded: true } : null
          );
        }
        setRealError("");

        // 2. Persistência no Supabase em segundo plano (sem refetch da lista completa)
        try {
          const result = await updateSupabaseCrmLead(supabaseSession, id, {
            crm_status: newStatus,
            crm_included: included,
          });
          if (result.row.crm_status !== newStatus || result.row.crm_included !== included) {
            throw new Error("O Supabase não confirmou a atualização do status.");
          }
          // Evita race condition se o usuário moveu este card novamente antes desta resposta
          if (statusMutationSeqRef.current.get(id) === nextSeq) {
            confirmedRowSnapshotRef.current.delete(id);
            setSupabaseSession(result.session);
            setRawSupabaseRows((rows) =>
              rows.map((row) => (row.chave === id ? result.row : row))
            );
          }
          return true;
        } catch (err) {
          if (err instanceof AccessError) onSignOut();
          const errMessage =
            err instanceof Error
              ? err.message
              : "Não foi possível salvar o status no Supabase.";

          // Reverte para a coluna original apenas se esta ainda for a mutação vigente deste lead
          if (statusMutationSeqRef.current.get(id) === nextSeq) {
            const snapshot = confirmedRowSnapshotRef.current.get(id);
            confirmedRowSnapshotRef.current.delete(id);
            if (snapshot) {
              setRawSupabaseRows((rows) =>
                rows.map((row) => (row.chave === id ? snapshot : row))
              );
            }
            setOptimisticUpdatedAt((prev) => {
              const next = { ...prev };
              delete next[id];
              return next;
            });
            if (selectedCrmLeadRef.current?.id === id && snapshot) {
              const restoredStatus =
                (snapshot.crm_status as LeadStatus) || "Em contato";
              setSelectedCrmLead({
                ...selectedCrmLeadRef.current,
                status: restoredStatus,
                crmIncluded: Boolean(snapshot.crm_included),
              });
            }
            setCrmToast({
              id: Date.now(),
              message: `${errMessage} O lead voltou para a etapa anterior.`,
            });
          }
          return false;
        }
      } else {
        setLeadStatusOverride(id, newStatus);
        setLeadCrmMembershipOverride(id, included);
        setOverrideVersion((v) => v + 1);
        if (selectedCrmLeadRef.current?.id === id) {
          setSelectedCrmLead(
            included
              ? { ...selectedCrmLeadRef.current, status: newStatus, crmIncluded: true }
              : null
          );
        }
        return true;
      }
    },
    [dataSourceMode, supabaseSession, onSignOut]
  );

  const handleBatchAddToCrm = async (ids: string[]): Promise<string[]> => {
    const moved: string[] = [];
    if (dataSourceMode === "supabase" && supabaseSession && ids.length > 1) {
      let session = supabaseSession;
      try {
        for (let index = 0; index < ids.length; index += 100) {
          const batch = await addRemoteLeadsToCrm(session, ids.slice(index, index + 100));
          moved.push(...batch.moved);
          session = batch.session;
        }
        setSupabaseSession(session);
      } catch (error) {
        if (error instanceof AccessError) onSignOut();
      }
      if (moved.length) {
        const updated = new Set(moved);
        setRawSupabaseRows(rows => rows.map(row => updated.has(row.chave)
          ? { ...row, crm_included: true, crm_status: "Em contato" } : row));
        lastSupabaseLoad.current = 0;
        setOverrideVersion(version => version + 1);
      }
    } else {
      for (const id of ids) {
        if (await handleCrmMembershipChange(id, true)) moved.push(id);
      }
    }
    setRealError(moved.length < ids.length ? "Alguns leads não foram atualizados. Verifique os selecionados e tente novamente." : "");
    return moved;
  };

  const handleCrmMembershipChange = async (id: string, included: boolean): Promise<boolean> => {
    const newStatus: LeadStatus = included ? "Em contato" : "Não contatado";
    if (dataSourceMode === "supabase") {
      if (!supabaseSession) {
        setRealError("Entre no Supabase para adicionar ou remover leads do CRM.");
        return false;
      }
      try {
        const result = await updateSupabaseCrmLead(supabaseSession, id, { crm_included: included, crm_status: newStatus });
        if (result.row.crm_included !== included || result.row.crm_status !== newStatus) throw new Error("O Supabase não confirmou a alteração do CRM.");
        setSupabaseSession(result.session);
        setRawSupabaseRows((rows) => [...rows.filter(row => row.chave !== id), result.row]);
        setRealError("");
      } catch (err) {
        if (err instanceof AccessError) onSignOut();
        setRealError(err instanceof Error ? err.message : "Não foi possível atualizar a participação no CRM.");
        return false;
      }
    } else if (dataSourceMode === "local") {
      setLeadCrmMembershipOverride(id, included);
      setLeadStatusOverride(id, newStatus);
    } else {
      setRealError("Conecte uma fonte real para incluir leads no CRM.");
      return false;
    }
    if (!included && selectedCrmLead?.id === id) setSelectedCrmLead(null);
    lastSupabaseLoad.current = 0;
    setOverrideVersion((v) => v + 1);
    return true;
  };

  return (
    <MotionConfig reducedMotion="user">
    <div className="min-h-screen bg-background text-foreground flex flex-col lg:flex-row font-sans transition-colors duration-200">
      {/* 1. Sidebar Fixa à Esquerda (260px) + Drawer Mobile */}
      <Sidebar
        activeTab={activeTab}
        onSelectTab={navigate}
        onGoHome={() => navigate("leads", "", true)}
        onOpenHelp={() => setIsHelpOpen(true)}
        isOpenMobile={isMobileMenuOpen}
        onCloseMobile={() => setIsMobileMenuOpen(false)}
      />

      {/* Conteúdo Principal (à direita da sidebar de 260px no desktop) */}
      <div className="flex-1 lg:pl-[220px] flex flex-col min-h-screen min-w-0 bg-background">
        {/* 2. Topbar com seletor de tema Claro/Escuro e status da conexão */}
        <Topbar
          onToggleMobileMenu={() => setIsMobileMenuOpen(true)}
          theme={theme}
          onToggleTheme={toggleTheme}
          dataSourceMode={dataSourceMode}
          isSupabaseAuthenticated={Boolean(supabaseSession)}
          isLoadingData={isLoadingReal}
          onRefreshData={handleRefreshActiveData}
          onOpenConfig={() => navigate("config")}
          onSignOut={onSignOut}
          userEmail={supabaseSession?.email}
        />

        {/* 3. Área de Conteúdo */}
        <main className="flex-1 p-4 sm:p-6 md:p-8 max-w-[1600px] w-full mx-auto safe-pb">
          {activeTab === "leads" && (
            <LeadsView
              key={homeVersion}
              onOpenCrm={(status) => navigate("crm", status)}
              searchQuery=""
              dataSourceMode={dataSourceMode}
              realLeads={leadsOutsideCrm}
              allLeadsSummary={activeSummaryForReports}
              supabaseSession={supabaseSession}
              remoteVersion={overrideVersion}
              onSessionUpdate={setSupabaseSession}
              onSessionInvalid={onSignOut}
              isLoadingReal={isLoadingReal}
              realError={realError}
              isSupabaseAuthenticated={Boolean(supabaseSession)}
              onMutateRealLeads={() => setOverrideVersion((v) => v + 1)}
              onOpenConfig={() => navigate("config")}
              onCrmMembershipChange={handleCrmMembershipChange}
              onBatchAddToCrm={handleBatchAddToCrm}
            />
          )}

          {activeTab === "crm" && (
            <CrmTab
              stageFilter={crmFilter}
              leads={activeLeadsForCrm}
              availableLeads={realLeads}
              searchCandidates={dataSourceMode === "supabase" ? searchCrmCandidates : undefined}
              onAddToCrm={(id) => handleCrmMembershipChange(id, true)}
              onStatusChange={handleCrmStatusChange}
              onRemoveFromCrm={(id) => handleCrmMembershipChange(id, false)}
              errorMessage={realError}
              toastMessage={crmToast}
              onDismissToast={() => setCrmToast(null)}
              onSelectLead={(lead) => setSelectedCrmLead(lead)}
            />
          )}

          {activeTab === "config" && (
            <ConfigTab />
          )}

          {activeTab === "relatorios" && dataSourceMode === "supabase" && supabaseSession && (
            <RemoteReports session={supabaseSession} version={overrideVersion} onSessionInvalid={onSignOut} />
          )}
          {activeTab === "relatorios" && dataSourceMode !== "supabase" && (
            <RelatoriosTab
              summary={activeSummaryForReports}
              leads={dataSourceMode === "mock" ? undefined : realLeads}
              onExportFullCSV={() => {
                if (dataSourceMode === "local") {
                  window.open("/api/exportar", "_blank");
                  return;
                }
                downloadLeadsCsv(realLeads, "pharmaleads_relatorio_completo");
              }}
            />
          )}
        </main>
      </div>

      {/* Modal de Detalhes no CRM */}
      <LeadDetailsModal
        lead={selectedCrmLead}
        onClose={() => setSelectedCrmLead(null)}
        onChangeStatus={handleCrmStatusChange}
      />

      {/* Modal de Ajuda */}
      <HelpModal isOpen={isHelpOpen} onClose={() => setIsHelpOpen(false)} />
    </div>
    </MotionConfig>
  );
}

export default App;
