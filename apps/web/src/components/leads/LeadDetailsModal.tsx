import { useState } from "react";
import {
  ExternalLink,
  MapPin,
  Building,
  Globe,
  Mail,
  Phone,
  Star,
  Navigation,
  Clock,
  BriefcaseBusiness,
} from "lucide-react";
import { formatCNPJ, formatPhone } from "../../lib/formatters";
import { normalizeWhatsAppNumber, whatsAppUrl, type WhatsAppState, type WhatsAppVerification } from "../../lib/whatsapp";
import { StatusBadge } from "./StatusBadge";
import { Modal } from "../ui/modal";
import { ui } from "../../lib/ui";
import { cn } from "../../lib/utils";
import type { LeadItem, LeadStatus } from "../../lib/mock-leads";
import { parseLeadEmails } from "../../lib/email";

interface LeadDetailsModalProps {
  lead: LeadItem | null;
  onClose: () => void;
  onChangeStatus?: (leadId: string, status: LeadStatus) => void;
  onAddToCrm?: (leadId: string) => void;
  onVerifyWhatsApp?: (leadId: string, verification: WhatsAppVerification) => Promise<void>;
  showStatusControls?: boolean;
}

const SITUACAO_LABELS: Record<string, string> = {
  ativa_ou_desconhecida: "Ativa ou desconhecida",
  fechada_temporariamente: "Fechada temporariamente",
  fechada_permanentemente: "Fechada permanentemente",
  fechada: "Fechada",
};

const WEEKDAYS = [
  ["monday", "Segunda-feira"], ["tuesday", "Terça-feira"], ["wednesday", "Quarta-feira"],
  ["thursday", "Quinta-feira"], ["friday", "Sexta-feira"], ["saturday", "Sábado"], ["sunday", "Domingo"],
];

function weekdayOrder(day: string) {
  const normalized = day.trim().toLowerCase();
  const index = WEEKDAYS.findIndex(([english, portuguese]) => normalized === english || normalized === portuguese.toLowerCase());
  return index === -1 ? WEEKDAYS.length : index;
}

export function LeadDetailsModal({ lead, onClose, onChangeStatus, onAddToCrm, onVerifyWhatsApp, showStatusControls = true }: LeadDetailsModalProps) {
  const [verificationRequest, setVerificationRequest] = useState<{ id: string; saving: boolean; error?: string }>();
  const [numberDraft, setNumberDraft] = useState<{ id: string; value: string }>();
  const [testedNumber, setTestedNumber] = useState<{ id: string; number: string }>();
  if (!lead) return null;

  const emails = parseLeadEmails(lead.email);
  const horarios = [...(lead.horariosGoogle ?? [])].sort((a, b) => weekdayOrder(a.dia) - weekdayOrder(b.dia));
  const verification = lead.whatsappVerificacao;
  const originalCandidate = normalizeWhatsAppNumber(verification?.numero) ?? lead.whatsappPublicado ?? normalizeWhatsAppNumber(lead.telefone);
  const draft = numberDraft?.id === lead.id ? numberDraft.value : originalCandidate ?? "";
  const candidate = normalizeWhatsAppNumber(draft);
  const matchesVerification = candidate && candidate === normalizeWhatsAppNumber(verification?.numero);
  const tested = testedNumber?.id === lead.id && testedNumber.number === candidate;
  const verificationTime = verification && Date.parse(verification.verificado_em);
  const currentRequest = verificationRequest?.id === lead.id ? verificationRequest : undefined;
  const saveVerification = async (estado: WhatsAppState) => {
    if (!candidate || !onVerifyWhatsApp || currentRequest?.saving) return;
    if (estado === "confirmado" && !tested) return;
    const id = lead.id;
    setVerificationRequest({ id, saving: true });
    try {
      await onVerifyWhatsApp(id, { numero: candidate, estado, verificado_em: new Date().toISOString() });
      setVerificationRequest(current => current?.id === id ? undefined : current);
    } catch (error) {
      setVerificationRequest(current => current?.id === id ? { id, saving: false,
        error: error instanceof Error ? error.message : "Não foi possível salvar a confirmação." } : current);
    }
  };

  return (
    <Modal
      open={Boolean(lead)}
      onClose={onClose}
      size="lg"
      title={lead.nome}
      description={
        lead.segmento
          ? `${lead.categoria || "Farmácia"} · Segmento: ${lead.segmento}`
          : lead.categoria || "Farmácia e Drogaria"
      }
      icon={<Building size={18} />}
      footer={
        <div className="w-full flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
          {showStatusControls && onChangeStatus && <div className="flex items-center gap-2 flex-wrap">
            <span className="text-xs text-muted-foreground font-medium">Alterar status:</span>
            <div className="flex items-center gap-1.5 flex-wrap">
              {(["Em contato", "Respondido", "Qualificado", "Não qualificado", ...(lead.crmIncluded ? [] : ["Não contatado"])] as LeadStatus[]).map(
                (st) => (
                  <button
                    key={st}
                    onClick={() => onChangeStatus(lead.id, st)}
                    className={cn(
                      "px-3 py-1 rounded-full text-xs font-semibold transition-all border",
                      lead.status === st
                        ? "bg-primary text-primary-foreground border-primary shadow-[var(--shadow-primary)]"
                        : "bg-muted text-muted-foreground border-border hover:text-foreground hover:border-primary/40"
                    )}
                  >
                    {st}
                  </button>
                )
              )}
            </div>
          </div>}

          {!showStatusControls && onAddToCrm && (
            <button onClick={() => onAddToCrm(lead.id)} className={cn(ui.btnBrand, "h-10 px-5 text-xs")}>
              <BriefcaseBusiness size={16} /> Adicionar ao CRM
            </button>
          )}

          <button onClick={onClose} className={cn(ui.btnSecondary, "h-10 px-5 text-xs")}>
            Fechar
          </button>
        </div>
      }
    >
      <div className="space-y-4">
        <div className="flex items-center justify-end gap-2 flex-wrap">
          {showStatusControls && <div className="mr-auto flex items-center gap-2">
            <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
              Status Atual:
            </span>
            <StatusBadge status={lead.status} />
          </div>}

          {lead.link && (
            <a
              href={lead.link}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 text-xs font-semibold text-brand hover:underline"
            >
              <Navigation size={13} /> Abrir no Google Maps <ExternalLink size={12} />
            </a>
          )}
        </div>

        {/* Grade de Informações */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5 text-sm">
          {/* CNPJ / Identificador */}
          <div className="p-3.5 rounded-xl bg-surface border border-border">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider block mb-1">
              CNPJ / Registro
            </span>
            <span className="font-mono text-foreground font-semibold">{formatCNPJ(lead.cnpj)}</span>
            {lead.cnpj && lead.cnpjOrigem && <a href={lead.cnpjOrigem} target="_blank" rel="noreferrer" className="mt-1 block text-xs text-brand hover:underline">Fonte do CNPJ: site vinculado no Maps · confiança média</a>}
          </div>

          {/* Localização */}
          <div className="p-3.5 rounded-xl bg-surface border border-border">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
              <MapPin size={12} className="text-brand" /> Localidade
            </span>
            <span className="text-foreground font-medium">
              {lead.cidade} / {lead.uf} {lead.bairro ? `· ${lead.bairro}` : ""}
            </span>
          </div>

          {/* Telefone e WhatsApp */}
          <div className="p-3.5 rounded-xl bg-surface border border-border">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
              <Phone size={12} className="text-brand" /> Telefone de Contato
            </span>
            <div className="flex items-center justify-between gap-2">
              <span className="text-foreground font-medium tabular-nums">
                {formatPhone(lead.telefone)}
              </span>
            </div>
            {(onVerifyWhatsApp || lead.whatsappLink) && (
              <div className="mt-3 space-y-2 border-t border-border pt-2.5">
                <p className="text-xs text-muted-foreground">Telefone cadastrado não comprova WhatsApp ativo. Abra o número e confira a conta antes de confirmar.</p>
                {onVerifyWhatsApp && <label className="block text-xs text-muted-foreground">
                  Número do WhatsApp (pode ser diferente do telefone)
                  <input type="tel" value={draft} className={cn(ui.input, "mt-1")}
                    onChange={event => { setNumberDraft({ id: lead.id, value: event.target.value }); setTestedNumber(undefined); }} />
                </label>}
                <p className="text-sm font-medium text-foreground">
                  {matchesVerification && verification?.estado === "confirmado" ? (verification?.metodo === "zapi" || verification?.metodo === "evolution" ? "WhatsApp confirmado automaticamente" : "WhatsApp confirmado manualmente")
                    : matchesVerification && verification?.estado === "indisponivel" ? "WhatsApp indisponível na última verificação"
                    : candidate && candidate === lead.whatsappPublicado ? "WhatsApp publicado no site, aguardando confirmação"
                    : "Número não verificado no WhatsApp"}
                </p>
                <p className="text-xs text-muted-foreground">{candidate ? formatPhone(candidate.slice(2)) : "Informe um número com DDD"}
                  {matchesVerification && verificationTime && Number.isFinite(verificationTime)
                    ? ` · Verificado em ${new Date(verificationTime).toLocaleDateString("pt-BR")}` : ""}
                </p>
                {candidate && <a
                  href={whatsAppUrl(candidate)}
                  onClick={() => setTestedNumber({ id: lead.id, number: candidate })}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 text-xs text-brand hover:underline font-semibold"
                >
                  {matchesVerification && verification?.estado === "confirmado" ? "Abrir no WhatsApp" : "Testar número no WhatsApp"} <ExternalLink size={12} />
                </a>}
                {onVerifyWhatsApp && <div className="flex flex-wrap gap-2">
                  <button type="button" disabled={currentRequest?.saving || !candidate || !tested} className={cn(ui.btnSecondary, "h-9 px-3 text-xs")}
                    onClick={() => void saveVerification("confirmado")}>Confirmar WhatsApp</button>
                  <button type="button" disabled={currentRequest?.saving || !candidate} className={cn(ui.btnSecondary, "h-9 px-3 text-xs")}
                    onClick={() => void saveVerification("indisponivel")}>Marcar indisponível</button>
                </div>}
                {currentRequest?.error && <p role="alert" className="text-xs text-muted-foreground">{currentRequest.error}</p>}
              </div>
            )}
          </div>

          {Boolean(lead.whatsappConsultas?.length) && (
            <div className="p-3.5 rounded-xl bg-surface border border-border md:col-span-2">
              <h3 className="text-xs font-semibold text-foreground mb-2">Últimas consultas de WhatsApp</h3>
              <ul className="space-y-2 text-xs">
                {lead.whatsappConsultas?.map(attempt => (
                  <li key={attempt.numero} className="border-t border-border pt-2">
                    <p className="font-medium">{formatPhone(attempt.numero)} · {attempt.estado === "confirmado" ? "Conta encontrada"
                      : attempt.estado === "indisponivel" ? "Conta não encontrada" : "Consulta inconclusiva"}</p>
                    <p className="text-muted-foreground">{attempt.origem === "site_publicado" ? "Número publicado no site"
                      : attempt.origem === "telefone_cadastrado" ? "Telefone cadastrado" : "Verificação anterior"}
                      {Number.isFinite(Date.parse(attempt.verificado_em)) && ` · ${new Date(attempt.verificado_em).toLocaleString("pt-BR")}`}</p>
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Endereço Completo */}
          <div className="p-3.5 rounded-xl bg-surface border border-border md:col-span-2">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider block mb-1">
              Endereço Completo
            </span>
            <span className="text-foreground text-xs">
              {lead.endereco || `${lead.bairro}, ${lead.cidade} - ${lead.uf}`}
            </span>
          </div>

          {/* Site */}
          {lead.site && (
            <div className="p-3.5 rounded-xl bg-surface border border-border">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
                <Globe size={12} className="text-brand" /> Website
              </span>
              <a
                href={lead.site}
                target="_blank"
                rel="noreferrer"
                className="text-xs text-brand hover:underline truncate block font-medium"
              >
                {lead.site}
              </a>
            </div>
          )}

          {/* E-mail sempre visível, inclusive quando ainda não foi coletado */}
          <div className="p-3.5 rounded-xl bg-surface border border-border">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
              <Mail size={12} className="text-brand" /> E-mail
            </span>
            {emails.length ? (
              <div className="space-y-1">
                {emails.map(email => (
                  <a key={email} href={`mailto:${email}`} className="text-xs text-foreground hover:text-brand hover:underline break-all block">
                    {email}
                  </a>
                ))}
              </div>
            ) : (
              <span className="text-xs text-muted-foreground">Não informado</span>
            )}
          </div>

          {horarios.length > 0 && (
            <div className="p-3.5 rounded-xl bg-surface border border-border">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-2 flex items-center gap-1">
                <Clock size={12} className="text-brand" /> Horários publicados no Google
              </span>
              <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
                {horarios.map(({ dia, periodos }) => (
                  <div key={dia} className="contents">
                    <dt className="font-medium">{WEEKDAYS[weekdayOrder(dia)]?.[1] ?? dia}</dt>
                    <dd>{periodos.join(" · ")}</dd>
                  </div>
                ))}
              </dl>
            </div>
          )}

          {/* Avaliação Google */}
          {(lead.avaliacao != null || Boolean(lead.avaliacoesPorEstrelaGoogle?.length)) && (
            <div className="p-3.5 rounded-xl bg-surface border border-border">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
                <Star size={12} className="text-brand fill-current" /> Reputação Google
              </span>
              {lead.avaliacao != null && (
                <p className="text-foreground text-xs font-semibold">
                  {lead.avaliacao} ★{lead.qtdAvaliacoes != null && ` (${lead.qtdAvaliacoes.toLocaleString("pt-BR")} avaliações)`}
                </p>
              )}
              {Boolean(lead.avaliacoesPorEstrelaGoogle?.length) && (
                <ul aria-label="Avaliações por estrelas" className="mt-2 space-y-1 text-xs">
                  {lead.avaliacoesPorEstrelaGoogle?.map(({ estrelas, quantidade }) => (
                    <li key={estrelas} className="flex justify-between gap-2">
                      <span>{estrelas} {estrelas === 1 ? "estrela" : "estrelas"}</span>
                      <span>{quantidade.toLocaleString("pt-BR")}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {Boolean(lead.avaliacoesRecentes?.length) && (
            <div className="p-3.5 rounded-xl bg-surface border border-border md:col-span-2">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider block mb-2">Avaliações recentes disponíveis</span>
              <div className="space-y-2">
                {lead.avaliacoesRecentes?.map((avaliacao, index) => (
                  <div key={index} className="border-t border-border pt-2 text-xs">
                    <span className="font-semibold">{avaliacao.nota ? `${avaliacao.nota} ★` : "Sem nota"}</span>
                    {avaliacao.data && <span className="ml-2 text-muted-foreground">{/^\d{16}$/.test(avaliacao.data) ? new Date(Number(avaliacao.data) / 1000).toLocaleDateString("pt-BR") : avaliacao.data}</span>}
                    {avaliacao.texto && <p className="mt-1 text-foreground">{avaliacao.texto}</p>}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Origem & Situação */}
          <div className="p-3.5 rounded-xl bg-surface border border-border">
            <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider block mb-1">
              Origem & Situação
            </span>
            <span className="text-foreground text-xs font-medium">
              {lead.origem}
              {lead.situacao ? ` · ${SITUACAO_LABELS[lead.situacao] || lead.situacao}` : ""}
            </span>
          </div>

          {/* Última Coleta */}
          {lead.ultimaColeta && (
            <div className="p-3.5 rounded-xl bg-surface border border-border md:col-span-2">
              <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider mb-1 flex items-center gap-1">
                <Clock size={12} className="text-brand" /> Última Coleta Sincronizada
              </span>
              <span className="text-foreground text-xs font-mono">
                {new Date(lead.ultimaColeta).toLocaleString("pt-BR")}
              </span>
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
