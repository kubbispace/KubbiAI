import { useQuery } from "@tanstack/react-query";
import { Command } from "cmdk";
import {
  Activity,
  Bot,
  Boxes,
  ChartColumnBig,
  FileInput,
  FilePlus2,
  House,
  Inbox,
  Keyboard,
  Library,
  ListTodo,
  type LucideIcon,
  MessageSquareText,
  Moon,
  Network,
  Plug,
  Plug2,
  Search,
  SlidersHorizontal,
  SquareKanban,
  WandSparkles,
  Workflow,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { useNavigate } from "react-router-dom";
import { knowledge } from "../api/knowledge";
import { useSession } from "../context/session";
import { useShell } from "../context/shell";
import { useTheme } from "../context/theme";
import { useI18n } from "../i18n";
import { useAgents, useCards, useConnectors } from "../lib/queries";
import { KindIcon } from "../pages/library/shared";
import { StageGlyph } from "./StatusGlyph";
import { Dialog } from "./ui/dialog";
import { Kbd } from "./ui/field";

function Item({ value, onSelect, icon, children, hint, forceMount }: { value: string; onSelect: () => void; icon: ReactNode; children: ReactNode; hint?: ReactNode; forceMount?: boolean }) {
  return (
    <Command.Item value={value} onSelect={onSelect} forceMount={forceMount} className="flex h-9 cursor-pointer items-center gap-2.5 rounded-md px-3 text-[13px]">
      <span className="flex w-4 justify-center text-muted">{icon}</span>
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {hint}
    </Command.Item>
  );
}

function PaletteBody({ onDone }: { onDone: () => void }) {
  const { t, tr } = useI18n();
  const navigate = useNavigate();
  const { open } = useShell();
  const { myTeams, teams } = useSession();
  const spaces = myTeams.length ? myTeams : teams;
  const [theme, toggleTheme] = useTheme();
  const cards = useCards({});
  const agents = useAgents();
  const connectors = useConnectors();
  const library = useQuery({ queryKey: ["knowledge", "resources", { palette: true }], queryFn: ({ signal }) => knowledge.resources({}, signal), retry: false, staleTime: 60_000 });
  const [search, setSearch] = useState("");
  // "HAR", "har-1", "HAR-12": a key prefix of some item puts the items group first.
  const term = search.trim().toLowerCase();
  const looksLikeKey = /^[a-z]{2,10}(-\d*)?$/i.test(term) && (cards.data ?? []).some((card) => card.key.toLowerCase().startsWith(term));
  const go = (to: string) => {
    onDone();
    navigate(to);
  };

  const pages: { to: string; label: string; icon: LucideIcon; keywords?: string }[] = [
    { to: "/", label: t("nav.home"), icon: House, keywords: tr("home dashboard", "inicio dashboard") },
    { to: "/inbox", label: t("nav.inbox"), icon: Inbox, keywords: tr("notifications", "notificações") },
    { to: "/trabalho", label: t("nav.work"), icon: ListTodo, keywords: tr("work jira board backlog list items stories bugs epics sprint spaces", "trabalho jira quadro backlog lista itens histórias bugs épicos sprint espaços") },
    { to: "/esteira", label: t("palette.page.my_pipeline"), icon: SquareKanban, keywords: tr("pipeline ai refinement spec cards", "esteira ia refinamento spec cards") },
    { to: "/agentes", label: t("nav.agents"), icon: Bot, keywords: tr("agents", "agentes") },
    { to: "/heartbeats", label: t("nav.heartbeats"), icon: Activity },
    { to: "/conectores", label: t("nav.connectors"), icon: Plug, keywords: tr("connectors keys api", "conectores chaves api") },
    { to: "/organograma", label: t("nav.org_chart"), icon: Network, keywords: tr("org chart people teams github", "organograma pessoas times github") },
    { to: "/biblioteca", label: t("nav.library"), icon: Library, keywords: tr("library docs skills instructions runbooks knowledge", "biblioteca documentos skills instruções runbooks conhecimento") },
    { to: "/skills", label: t("nav.my_skills"), icon: WandSparkles, keywords: tr("skills guardrails catalog personal enable pause", "skills guardrails catálogo pessoais ativar pausar") },
    { to: "/skills?aba=catalogo", label: t("palette.page.skill_catalog"), icon: WandSparkles, keywords: tr("templates guardrails catalog install", "modelos guardrails catálogo instalar") },
    { to: "/biblioteca?aba=revisoes", label: t("palette.page.library_reviews"), icon: Library, keywords: tr("reviews approve reject tech lead", "revisões aprovar recusar tech lead") },
    { to: "/produtos", label: t("nav.people_teams"), icon: Boxes, keywords: tr("people teams members github products", "pessoas times membros github produtos") },
    { to: "/integracoes", label: t("nav.integrations"), icon: Plug2, keywords: tr("integrations github app keys", "integrações github app chaves") },
    { to: "/preferencias", label: t("nav.preferences"), icon: SlidersHorizontal, keywords: tr("preferences default model personal", "preferências modelo padrão pessoal") },
    { to: "/boas-vindas", label: t("nav.initial_setup"), icon: Workflow, keywords: tr("onboarding setup", "onboarding configuração inicial") },
  ];

  const itemsGroup = cards.data && cards.data.length > 0 && (
    <Command.Group heading={t("palette.group.items")}>
      {cards.data.slice(0, 200).map((card) => (
        <Item
          key={card.key}
          value={`${card.key} ${card.title}`}
          icon={<StageGlyph stage={card.stage} size="sm" />}
          onSelect={() => go(`/itens/${encodeURIComponent(card.key)}`)}
          hint={<span className="font-mono text-xs text-subtle">{card.key}</span>}
        >
          {card.title}
        </Item>
      ))}
    </Command.Group>
  );

  const actionsGroup = (
    <Command.Group heading={t("palette.group.actions")}>
      <Item value={tr("create item new requirement story bug card", "criar item novo requisito história bug card")} icon={<FilePlus2 className="size-4" aria-hidden="true" />} onSelect={() => open("create")} hint={<Kbd>C</Kbd>}>
        {t("nav.create_item")}
      </Item>
      <Item value={tr("create item ai pipeline refinement", "criar item esteira ia novo requisito refinamento")} icon={<SquareKanban className="size-4" aria-hidden="true" />} onSelect={() => open("create", { pipeline: true })}>
        {t("palette.action.create_pipeline")}
      </Item>
      <Item value={tr("request another team form intake", "pedir a outro time pedido formulário solicitar")} icon={<FileInput className="size-4" aria-hidden="true" />} onSelect={() => go("/pedidos")}>
        {t("palette.action.request_team")}
      </Item>
      <Item value={tr("upload document library runbook", "enviar documento biblioteca")} icon={<Library className="size-4" aria-hidden="true" />} onSelect={() => go("/biblioteca?novo=documento")}>
        {t("palette.action.upload_doc")}
      </Item>
      <Item value={tr("new skill library", "nova skill biblioteca")} icon={<KindIcon kind="skill" className="text-inherit" />} onSelect={() => go("/biblioteca?aba=skills&novo=skill")}>
        {t("palette.action.new_skill")}
      </Item>
      <Item value={tr("new instruction library", "nova instrução biblioteca")} icon={<KindIcon kind="instruction" className="text-inherit" />} onSelect={() => go("/biblioteca?aba=instrucoes&novo=instrucao")}>
        {t("palette.action.new_instruction")}
      </Item>
      <Item value={tr("light dark theme", "tema claro escuro")} icon={<Moon className="size-4" aria-hidden="true" />} onSelect={() => { toggleTheme(); onDone(); }}>
        {theme === "dark" ? t("nav.theme_light") : t("nav.theme_dark")}
      </Item>
      <Item value={tr("keyboard shortcuts help", "atalhos teclado ajuda")} icon={<Keyboard className="size-4" aria-hidden="true" />} onSelect={() => open("shortcuts")} hint={<Kbd>?</Kbd>}>
        {t("nav.shortcuts")}
      </Item>
    </Command.Group>
  );

  const gotoGroup = (
    <Command.Group heading={t("palette.group.goto")}>
      {pages.map((page) => {
        const Icon = page.icon;
        return (
          <Item key={page.to} value={`${page.label} ${page.keywords ?? ""}`} icon={<Icon className="size-4" aria-hidden="true" />} onSelect={() => go(page.to)}>
            {page.label}
          </Item>
        );
      })}
      {spaces.map((team) => (
        <Item key={`espaco-${team.id}`} value={`space work espaço trabalho ${team.name} board quadro`} icon={<ListTodo className="size-4" aria-hidden="true" />} onSelect={() => go(`/trabalho/${encodeURIComponent(String(team.id))}/quadro`)}>
          {t("nav.work")} · {team.name}
        </Item>
      ))}
      <Item value="chat conversation investigation question ai incident conversa investigação pergunta ia incidente" icon={<MessageSquareText className="size-4" aria-hidden="true" />} onSelect={() => go("/chat")}>
        {t("nav.chat")}
      </Item>
      <Item value="dashboards charts metrics painéis gráficos" icon={<ChartColumnBig className="size-4" aria-hidden="true" />} onSelect={() => go("/dashboards")}>
        {t("nav.dashboards")}
      </Item>
    </Command.Group>
  );

  return (
    <Command label={t("palette.label")} loop className="flex max-h-[min(520px,70vh)] flex-col">
      <Command.Input
        data-autofocus
        value={search}
        onValueChange={setSearch}
        placeholder={t("palette.placeholder")}
        className="h-12 w-full shrink-0 border-b border-border-soft bg-transparent px-4 text-base outline-none placeholder:text-subtle"
      />
      <Command.List className="min-h-0 flex-1 overflow-y-auto p-1.5">
        <Command.Empty className="px-4 py-6 text-center text-sm text-muted">{t("palette.empty")}</Command.Empty>
        {/* Something that looks like a key (HAR-12) puts the items first; Enter runs the first match. */}
        {looksLikeKey ? (
          <>
            {itemsGroup}
            {actionsGroup}
            {gotoGroup}
          </>
        ) : (
          <>
            {actionsGroup}
            {gotoGroup}
            {itemsGroup}
          </>
        )}
        {library.data && library.data.length > 0 && (
          <Command.Group heading={t("palette.group.library")}>
            {library.data.slice(0, 200).map((resource) => (
              <Item
                key={String(resource.id)}
                value={`library biblioteca ${resource.kind} ${resource.title} ${resource.description ?? ""}`}
                icon={<KindIcon kind={resource.kind} />}
                onSelect={() => go(`/biblioteca/${encodeURIComponent(String(resource.id))}`)}
                hint={<span className="font-mono text-xs text-subtle">v{resource.current_version}</span>}
              >
                {resource.title}
              </Item>
            ))}
          </Command.Group>
        )}
        {agents.data && agents.data.length > 0 && (
          <Command.Group heading={t("palette.group.agents")}>
            {agents.data.map((agent) => (
              <Item key={String(agent.id)} value={`agent agente ${agent.name} ${agent.purpose}`} icon={<Bot className="size-4" aria-hidden="true" />} onSelect={() => go(`/agentes?agente=${agent.id}`)}>
                {agent.name}
              </Item>
            ))}
          </Command.Group>
        )}
        {connectors.data && connectors.data.length > 0 && (
          <Command.Group heading={t("palette.group.connectors")}>
            {connectors.data.map((connector) => (
              <Item key={String(connector.id)} value={`connector conector ${connector.name}`} icon={<Plug className="size-4" aria-hidden="true" />} onSelect={() => go(`/conectores/${connector.id}`)}>
                {connector.name}
              </Item>
            ))}
          </Command.Group>
        )}
        {search.trim().length > 1 && (
          <Command.Group heading={t("palette.group.knowledge")} forceMount>
            <Item
              forceMount
              value="zz-search-library-content"
              icon={<Search className="size-4" aria-hidden="true" />}
              onSelect={() => go(`/biblioteca?em=conteudo&q=${encodeURIComponent(search.trim())}`)}
            >
              {t("palette.search_library_content", { query: search.trim() })}
            </Item>
          </Command.Group>
        )}
      </Command.List>
      <footer className="flex shrink-0 items-center gap-3 border-t border-border-soft px-4 py-2 text-xs text-subtle">
        <span className="flex items-center gap-1"><Kbd>↑</Kbd><Kbd>↓</Kbd> {t("palette.footer.navigate")}</span>
        <span className="flex items-center gap-1"><Kbd>Enter</Kbd> {t("palette.footer.open")}</span>
        <span className="flex items-center gap-1"><Kbd>Esc</Kbd> {t("palette.footer.close")}</span>
      </footer>
    </Command>
  );
}

/** Ctrl+K palette: cmdk (CSSOM only) inside a native <dialog>, never Command.Dialog. */
export function CommandPalette() {
  const { t } = useI18n();
  const { panel, close } = useShell();
  return (
    <Dialog open={panel === "palette"} onClose={close} label={t("palette.label")} size="md" header={<span className="hidden" />} bodyClassName="overflow-hidden p-0" className="mt-[12vh] mb-auto">
      <PaletteBody onDone={close} />
    </Dialog>
  );
}
