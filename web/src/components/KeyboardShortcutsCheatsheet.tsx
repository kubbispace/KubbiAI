// Adapted from Paperclip — ui/src/components/KeyboardShortcutsCheatsheet.tsx (commit fb66325).
// Copyright (c) 2025 Paperclip AI. MIT License: see web/THIRD_PARTY_NOTICES.md.
// Changes: i18n labels, KubbiAI sections, and native <dialog> instead of Radix Dialog.
import { Fragment } from "react";
import { useI18n } from "../i18n";
import { Dialog } from "./ui/dialog";
import { Kbd } from "./ui/field";

interface ShortcutEntry {
  keys: string[];
  label: string;
  /** Simultaneous chord ("+") instead of a "then" sequence. */
  combo?: boolean;
}

export function KeyboardShortcutsCheatsheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { tr } = useI18n();
  const sections: { title: string; shortcuts: ShortcutEntry[] }[] = [
    {
      title: tr("General", "Geral"),
      shortcuts: [
        { keys: ["Ctrl", "K"], label: tr("Open command palette", "Abrir a paleta de comandos"), combo: true },
        { keys: ["/"], label: tr("Search this page", "Buscar nesta página") },
        { keys: ["c"], label: tr("Create item (in open space)", "Criar item (no espaço aberto)") },
        { keys: ["["], label: tr("Collapse or show sidebar", "Recolher ou mostrar o menu") },
        { keys: ["?"], label: tr("Show keyboard shortcuts", "Mostrar os atalhos") },
        { keys: ["Esc"], label: tr("Close panel or dialog", "Fechar o painel ou o diálogo") },
        { keys: ["g", "h"], label: tr("Go to Home", "Ir para o início") },
        { keys: ["g", "i"], label: tr("Go to Inbox", "Ir para a Inbox") },
        { keys: ["g", "e"], label: tr("Go to your space AI Pipeline", "Ir para a Esteira IA do seu espaço") },
      ],
    },
    {
      title: tr("Work", "Trabalho"),
      shortcuts: [
        { keys: ["j"], label: tr("Next item in list", "Próximo item da lista") },
        { keys: ["k"], label: tr("Previous item", "Item anterior") },
        { keys: ["Enter"], label: tr("Open item", "Abrir o item") },
        { keys: ["v"], label: tr("Toggle List and Board", "Alternar Lista e Quadro") },
      ],
    },
    {
      title: "Inbox",
      shortcuts: [
        { keys: ["j"], label: tr("Next notification", "Próxima notificação") },
        { keys: ["k"], label: tr("Previous notification", "Notificação anterior") },
        { keys: ["Enter"], label: tr("Open item", "Abrir o item") },
        { keys: ["r"], label: tr("Mark as read", "Marcar como lida") },
        { keys: ["a"], label: tr("Archive", "Arquivar") },
      ],
    },
    {
      title: "Item",
      shortcuts: [{ keys: ["Ctrl", "Enter"], label: tr("Send comment", "Enviar comentário"), combo: true }],
    },
  ];
  return (
    <Dialog open={open} onClose={onClose} title={tr("Keyboard shortcuts", "Atalhos de teclado")} size="sm" bodyClassName="px-0 pb-0">
      <div className="divide-y divide-border-soft border-t border-border-soft">
        {sections.map((section) => (
          <div key={section.title} className="px-5 py-3">
            <h3 className="mb-2 text-sm font-extrabold text-fg">{section.title}</h3>
            <div className="space-y-1.5">
              {section.shortcuts.map((shortcut) => (
                <div key={shortcut.label + shortcut.keys.join()} className="flex items-center justify-between gap-4">
                  <span className="text-[13px]">{shortcut.label}</span>
                  <div className="flex items-center gap-1">
                    {shortcut.keys.map((key, i) => (
                      <Fragment key={key}>
                        {i > 0 && <span className="text-xs text-subtle">{shortcut.combo ? "+" : tr("then", "depois")}</span>}
                        <Kbd>{key}</Kbd>
                      </Fragment>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      <p className="border-t border-border-soft px-5 py-3 text-xs text-muted">
        <Kbd>Esc</Kbd> {tr("closes · Shortcuts are disabled while typing in text fields.", "fecha · Os atalhos não funcionam dentro de campos de texto.")}
      </p>
    </Dialog>
  );
}
