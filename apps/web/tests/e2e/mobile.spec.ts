import { expect, test } from "@playwright/test";

test("mobile mantém ações, menus, detalhes e CRM dentro da tela", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.addInitScript(() => localStorage.setItem("pharmaleads-zofekhywrxlgziqcfeml-session", JSON.stringify({
    access_token: "test", refresh_token: "test", expires_at: Date.now() + 3600000,
  })));
  const lead = { chave: "mobile", nome: "Farmácia de Manipulação com nome completo para atendimento",
    endereco: "Rua A - Centro, Curitiba - PR", local_busca: "Curitiba, PR", segmento: "varejo",
    emails: "atendimento.farmacia@exemplo.com.br", telefone: "41999990000", crm_included: false,
    dados_brutos: { open_hours: '{"Monday":["08:00–18:00"]}' } };
  await page.route("**/auth/v1/user", route => route.fulfill({ json: { id: "677ed1e4-3e73-4f2c-951f-e77386f305da" } }));
  await page.route("**/rest/v1/rpc/leads_resumo", route => route.fulfill({ json: [{ totalLeads: 1, qualificados: 0, emContato: 0, estados: 1 }] }));
  await page.route("**/rest/v1/pharmaleads?**", route => route.fulfill({ json: [lead], headers: { "content-range": "0-0/1" } }));
  await page.route("**/api/collector", route => route.fulfill({ json: { run: null } }));
  await page.setViewportSize({ width: 320, height: 740 });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Leads – Farmácias" })).toBeVisible();
  const fits = async () => expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await fits();
    await expect(page.getByRole("button", { name: "Nova pesquisa", exact: true })).toBeVisible();
  }
  await page.setViewportSize({ width: 390, height: 800 });
  await page.getByRole("button", { name: "Notificações (1 nova)" }).click();
  const notification = page.getByText("Notificações", { exact: true });
  await expect(notification).toBeVisible();
  const bounds = await notification.locator("..").locator("..").boundingBox();
  expect(bounds!.x).toBeGreaterThanOrEqual(0);
  expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: /Leads encontrados/ }).click();
  await page.getByRole("button", { name: "Detalhes", exact: true }).filter({ visible: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await fits();
  const close = dialog.getByRole("button", { name: "Fechar", exact: true }).first();
  await expect(close).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("mobile-detalhes.png"), fullPage: true });
  await close.click();
  await page.getByRole("button", { name: "Abrir menu de navegação" }).click();
  await page.getByRole("button", { name: "CRM", exact: true }).filter({ visible: true }).click();
  await expect(page.getByRole("heading", { name: "CRM", exact: true })).toBeVisible();
  await fits();
  await page.screenshot({ path: test.info().outputPath("mobile-crm.png"), fullPage: true });
  expect(errors).toEqual([]);
});
