import { KeyRound } from "lucide-react";
import { useState } from "react";
import { api } from "../api/platform";
import type { AuthScheme, Id } from "../api/types";
import { useToast } from "../context/toast";
import { useI18n } from "../i18n";
import { keys, queryClient } from "../lib/queries";
import { InlineError } from "./QueryState";
import { Button } from "./ui/button";
import { Dialog } from "./ui/dialog";
import { Field, Input } from "./ui/field";

function hintFor(tr: (en: string, pt: string) => string, scheme?: AuthScheme, header?: string | null): string {
  if (scheme === "basic") return tr("Format: username:password.", "Formato usuário:senha.");
  if (scheme === "header") return tr(`Value for header ${header ?? ""}.`, `Valor do cabeçalho ${header ?? ""}.`);
  return tr("Token sent as Bearer.", "Token enviado como Bearer.");
}

/** Saves "my key" (or the team key) for a connector. The value never comes back to the browser. */
export function KeyDialog({
  connector,
  scope = "user",
  onClose,
}: {
  connector: { id: Id; name: string; auth_scheme?: AuthScheme; auth_header?: string | null };
  scope?: "user" | "team";
  onClose: () => void;
}) {
  const { t, tr } = useI18n();
  const toast = useToast();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const title = scope === "user" ? tr("My key", "Minha chave") : tr("Team key", "Chave do time");
  const submit = async () => {
    if (!value) return;
    setBusy(true);
    setError(null);
    try {
      await api.putCredential(connector.id, scope, value);
      setValue("");
      void queryClient.invalidateQueries({ queryKey: keys.connector(connector.id) });
      void queryClient.invalidateQueries({ queryKey: keys.connectors });
      void queryClient.invalidateQueries({ queryKey: keys.catalog });
      void queryClient.invalidateQueries({ queryKey: keys.me });
      toast.success(tr(`${title} for ${connector.name} saved.`, `${title} de ${connector.name} configurada.`));
      onClose();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      size="sm"
      title={`${title} · ${connector.name}`}
      onClose={onClose}
      onSubmit={() => void submit()}
      footer={
        <>
          <Button onClick={onClose} disabled={busy}>
            {t("common.cancel")}
          </Button>
          <Button type="submit" variant="solid" busy={busy} disabled={!value} icon={<KeyRound className="size-3.5" aria-hidden="true" />}>
            {tr("Save key", "Salvar chave")}
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        <Field label={tr("Value", "Valor")} hint={hintFor(tr, connector.auth_scheme, connector.auth_header)}>
          {(control) => <Input {...control} type="password" mono autoFocus autoComplete="new-password" spellCheck={false} value={value} onChange={(e) => setValue(e.target.value)} />}
        </Field>
        <InlineError error={error} />
      </div>
    </Dialog>
  );
}
