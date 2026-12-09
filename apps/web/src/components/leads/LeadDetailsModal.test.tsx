import { render, screen, within } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { LeadDetailsModal } from "./LeadDetailsModal";
import { mapRawLeadsToItems } from "../../lib/backend";
import type { Lead } from "../../lib/crm";

function leadWithEmails(emails: string, dados_brutos?: Lead["dados_brutos"]) {
  const row: Lead = {
    chave: "email-test", nome: "Farmácia real", segmento: "varejo", categoria: "Farmácia",
    endereco: "Curitiba, PR", local_busca: "Curitiba, PR", telefone: "", telefone_normalizado: "",
    celular: 0, whatsapp_link: "", site: "", emails, situacao: "ativa_ou_desconhecida",
    avaliacao: "", qtd_avaliacoes: "", latitude: "", longitude: "", link: "", dados_brutos,
  };
  return mapRawLeadsToItems([row])[0];
}

test("mostra dados públicos do Google e abre a ficha usando o Place ID", () => {
  const lead = leadWithEmails("", {
    open_hours: '{"Sunday":["Fechado"],"Monday":["08:00–12:00","13:00–18:00"]}',
    reviews_per_rating: { "5": 7, "1": 0 },
    place_id: "ChIJ-farmacia",
  });
  render(<LeadDetailsModal lead={lead} onClose={vi.fn()} />);
  expect(screen.getAllByRole("term").map(term => term.textContent)).toEqual(["Segunda-feira", "Domingo"]);
  expect(screen.getByText("08:00–12:00 · 13:00–18:00")).toBeInTheDocument();
  const ratings = within(screen.getByRole("list", { name: "Avaliações por estrelas" }));
  expect(ratings.getByText("5 estrelas")).toBeInTheDocument();
  expect(ratings.getByText("7")).toBeInTheDocument();
  const href = screen.getByRole("link", { name: "Abrir no Google Maps" }).getAttribute("href");
  expect(new URL(href!).searchParams.get("query_place_id")).toBe("ChIJ-farmacia");
});

test("omite horários inválidos e contagem por estrelas sem dados", () => {
  const lead = leadWithEmails("", { open_hours: "null", reviews_per_rating: '{"1":0,"5":0}' });
  render(<LeadDetailsModal lead={lead} onClose={vi.fn()} />);
  expect(screen.queryByText("Horários publicados no Google")).not.toBeInTheDocument();
  expect(screen.queryByRole("list", { name: "Avaliações por estrelas" })).not.toBeInTheDocument();
});

test("telefone comum não vira WhatsApp confirmado e exige conferência manual do número escolhido", async () => {
  const save = vi.fn(async () => {});
  const lead = { ...leadWithEmails(""), telefone: "(12) 3207-0978" };
  render(<LeadDetailsModal lead={lead} onClose={vi.fn()} onVerifyWhatsApp={save} />);
  expect(screen.getByText("Número não verificado no WhatsApp")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Confirmar WhatsApp" })).toBeDisabled();
  const input = screen.getByRole("textbox", { name: /Número do WhatsApp/ });
  await userEvent.clear(input);
  await userEvent.type(input, "(12) 99999-0000");
  const link = screen.getByRole("link", { name: /Testar número no WhatsApp/ });
  expect(link).toHaveAttribute("href", "https://wa.me/5512999990000");
  await userEvent.click(link);
  await userEvent.click(screen.getByRole("button", { name: "Confirmar WhatsApp" }));
  expect(save).toHaveBeenCalledWith(lead.id, expect.objectContaining({ numero: "5512999990000", estado: "confirmado" }));
  await userEvent.type(input, "1");
  expect(screen.getByRole("button", { name: "Confirmar WhatsApp" })).toBeDisabled();
});

test("permite registrar indisponibilidade sem promover telefone a WhatsApp", async () => {
  const save = vi.fn(async () => {});
  const lead = { ...leadWithEmails(""), telefone: "(12) 3207-0978" };
  render(<LeadDetailsModal lead={lead} onClose={vi.fn()} onVerifyWhatsApp={save} />);
  await userEvent.click(screen.getByRole("button", { name: "Marcar indisponível" }));
  expect(save).toHaveBeenCalledWith(lead.id, expect.objectContaining({ numero: "551232070978", estado: "indisponivel" }));
});

test("mantém o campo E-mail visível quando não há endereço coletado", () => {
  render(<LeadDetailsModal lead={leadWithEmails("")} onClose={vi.fn()} onChangeStatus={vi.fn()} />);
  expect(screen.getByText("E-mail")).toBeInTheDocument();
  expect(within(screen.getByText("E-mail").parentElement!).getByText("Não informado")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /@/ })).not.toBeInTheDocument();
});

test("exibe e-mails do Supabase em links individuais, sem duplicatas", () => {
  render(<LeadDetailsModal lead={leadWithEmails("contato@farmacia.com.br, vendas@farmacia.com.br; contato@farmacia.com.br")} onClose={vi.fn()} onChangeStatus={vi.fn()} />);
  expect(screen.getAllByRole("link", { name: "contato@farmacia.com.br" })).toHaveLength(1);
  expect(screen.getByRole("link", { name: "contato@farmacia.com.br" })).toHaveAttribute("href", "mailto:contato@farmacia.com.br");
  expect(screen.getByRole("link", { name: "vendas@farmacia.com.br" })).toHaveAttribute("href", "mailto:vendas@farmacia.com.br");
  expect(within(screen.getByText("E-mail").parentElement!).queryByText("Não informado")).not.toBeInTheDocument();
});


test("distingue confirmação automática e exibe falhas por número", () => {
  const lead = leadWithEmails("", { whatsapp_consultas: [
    { numero: "554133334444", estado: "inconclusivo", origem: "site_publicado", verificado_em: "2026-12-09T10:00:00Z" },
  ] });
  lead.whatsappVerificacao = { numero: "5541999998888", estado: "confirmado", metodo: "evolution", verificado_em: "2026-12-09T10:00:00Z" };
  lead.whatsappLink = "https://wa.me/5541999998888";
  render(<LeadDetailsModal lead={lead} onClose={vi.fn()} />);
  expect(screen.getByText("WhatsApp confirmado automaticamente")).toBeInTheDocument();
  expect(screen.getByText(/Consulta inconclusiva/)).toBeInTheDocument();
  expect(screen.getByText(/Número publicado no site/)).toBeInTheDocument();
});
