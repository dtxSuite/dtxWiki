import { X } from "lucide-react";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { SegmentedControl } from "../../shared/components/SegmentedControl";
import {
  DESCRIPTION_KEY,
  editHeader,
  entryYaml,
  headerFields,
  headerProperties,
  headerText,
  headerWithText,
  parsePageDocument,
  propertyNameIsFree,
  setHeaderText,
  setHeaderYaml,
  type HeaderDisplay,
  type HeaderEntry,
} from "./pageFrontmatter";

type HeaderEditorProps = {
  disabled: boolean;
  /** The header as it is saved, with the page's own fields in it. */
  header: string;
  onChange: (header: string) => void;
};

/** Edits the page's header through inputs, or as the YAML that is saved. */
export function PagePropertiesEditor({ children, ...props }: HeaderEditorProps & {
  /** The inputs of the fields dtxWiki uses itself. */
  children: ReactNode;
}) {
  const { t } = useTranslation("pages");
  const [mode, setMode] = useState<"fields" | "yaml">("fields");
  const broken = headerFields(props.header).problem !== null;
  // Fixing the YAML does not take its editor away while it is in use.
  if (broken && mode !== "yaml") setMode("yaml");
  return (
    <div className="page-properties-editor">
      <SegmentedControl
        compact
        label={t("properties.viewLabel")}
        onChange={(next) => setMode(next as typeof mode)}
        options={[
          { key: "fields", label: t("properties.viewFields"), disabled: broken },
          { key: "yaml", label: "YAML" },
        ]}
        value={mode}
      />
      {mode === "yaml" ? <HeaderYaml {...props} /> : (
        <>
          <DraftTextarea
            commit={(text) => apply(editHeader(props.header, { [DESCRIPTION_KEY]: text.trim() ? text : null }), props.onChange)}
            disabled={props.disabled}
            error={t("editor.headerEditFailed")}
            label={t("properties.description")}
            value={headerFields(props.header).description ?? ""}
          />
          {children}
          <OtherProperties {...props} />
        </>
      )}
    </div>
  );
}

function apply(next: string | null, onChange: (header: string) => void): boolean {
  if (next === null) return false;
  onChange(next);
  return true;
}

/** Keeps the text being typed; `commit` returns false for text it cannot take. */
function DraftTextarea({ code = false, commit, disabled, error, hideLabel = false, label, value }: {
  code?: boolean;
  commit: (text: string) => boolean;
  disabled: boolean;
  error: string;
  hideLabel?: boolean;
  label: string;
  value: string;
}) {
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const text = draft ?? value;
  return (
    <div className="page-property-field">
      <label className={hideLabel ? "visually-hidden" : undefined} htmlFor={id}>{label}</label>
      <textarea
        aria-describedby={failed ? `${id}-error` : undefined}
        aria-invalid={failed || undefined}
        className={code ? "is-code" : undefined}
        disabled={disabled}
        id={id}
        onBlur={() => { if (!failed) setDraft(null); }}
        onChange={(event) => {
          setDraft(event.target.value);
          setFailed(!commit(event.target.value.replace(/\n+$/, "")));
        }}
        rows={code ? Math.min(12, text.split("\n").length + 1) : Math.min(6, Math.max(1, text.split("\n").length))}
        spellCheck={!code}
        value={text}
      />
      {failed ? <p className="field-error" id={`${id}-error`} role="alert">{error}</p> : null}
    </div>
  );
}

function OtherProperties({ disabled, header, onChange }: HeaderEditorProps) {
  const { t } = useTranslation("pages");
  const id = useId();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const [failure, setFailure] = useState<string | null>(null);
  const key = name.trim();

  function close() {
    setAdding(false);
    setName("");
    setValue("");
    setFailure(null);
  }

  function add() {
    if (!key) return;
    if (!propertyNameIsFree(header, key)) setFailure(t("properties.nameTaken", { name: key }));
    else if (apply(setHeaderText(header, key, value.replace(/\n+$/, "")), onChange)) close();
    else setFailure(t("editor.headerEditFailed"));
  }

  return (
    <div aria-labelledby={`${id}-title`} className="page-properties-other" role="group">
      <strong id={`${id}-title`}>{t("properties.other")}</strong>
      <p className="field-hint">{t("properties.otherHint")}</p>
      {headerProperties(header).map((entry) => (
        <PropertyRow disabled={disabled} entry={entry} header={header} key={entry.key} onChange={onChange} />
      ))}
      {adding ? (
        <div className="page-property-new">
          <label htmlFor={`${id}-name`}>{t("properties.name")}</label>
          <input
            autoFocus
            id={`${id}-name`}
            maxLength={120}
            onChange={(event) => { setName(event.target.value); setFailure(null); }}
            value={name}
          />
          <label htmlFor={`${id}-value`}>{t("properties.value")}</label>
          <textarea id={`${id}-value`} onChange={(event) => setValue(event.target.value)} rows={2} value={value} />
          {failure ? <p className="field-error" role="alert">{failure}</p> : null}
          <div className="page-property-new-actions">
            <button className="icon-button text-button" onClick={close} type="button">{t("properties.cancel")}</button>
            <button className="icon-button text-button primary" disabled={!key || disabled} onClick={add} type="button">{t("properties.add")}</button>
          </div>
        </div>
      ) : (
        <button className="page-property-add" disabled={disabled} onClick={() => setAdding(true)} type="button">
          + {t("properties.addProperty")}
        </button>
      )}
    </div>
  );
}

function PropertyRow({ disabled, entry, header, onChange }: HeaderEditorProps & { entry: HeaderEntry }) {
  const { t } = useTranslation("pages");
  const [open, setOpen] = useState(false);
  const [failed, setFailed] = useState(false);
  const nested = entry.text === null;
  return (
    <div className="page-property-row">
      <span className="page-property-name" title={entry.key}>{entry.key}</span>
      {nested ? (
        <button aria-expanded={open} className="page-property-nested" disabled={disabled} onClick={() => setOpen(!open)} type="button">
          <span>{summary(entry.display, t)}</span>
          <span>{t(open ? "properties.collapse" : "properties.edit")}</span>
        </button>
      ) : (
        <DraftTextarea
          commit={(text) => apply(setHeaderText(header, entry.key, text), onChange)}
          disabled={disabled}
          error={t("editor.headerEditFailed")}
          hideLabel
          label={entry.key}
          value={entry.text ?? ""}
        />
      )}
      <button
        aria-label={t("properties.remove", { name: entry.key })}
        className="icon-button"
        disabled={disabled}
        onClick={() => setFailed(!apply(editHeader(header, { [entry.key]: null }), onChange))}
        type="button"
      >
        <X aria-hidden="true" size={14} />
      </button>
      {nested && open ? (
        <DraftTextarea
          code
          commit={(text) => apply(setHeaderYaml(header, entry.key, text), onChange)}
          disabled={disabled}
          error={t("properties.valueUnreadable")}
          hideLabel
          label={t("properties.yamlOf", { name: entry.key })}
          value={entryYaml(header, entry)}
        />
      ) : null}
      {failed ? <p className="field-error" role="alert">{t("editor.headerEditFailed")}</p> : null}
    </div>
  );
}

function summary(value: HeaderDisplay, t: (key: string, options: { count: number }) => string) {
  if (typeof value === "string") return value;
  return "items" in value
    ? t("properties.listCount", { count: value.items.length })
    : t("properties.fieldCount", { count: value.fields.length });
}

/** The whole header. Broken YAML is saved as typed; text that is no header is not. */
function HeaderYaml({ disabled, header, onChange }: HeaderEditorProps) {
  const { t } = useTranslation("pages");
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const text = draft ?? headerText(header).replace(/\n$/, "");
  const typed = headerWithText(text);
  const noHeader = typed !== "" && parsePageDocument(typed).header === "";
  const problem = headerFields(typed).problem;
  return (
    <div className="page-property-field">
      <label htmlFor={id}>{t("properties.yamlLabel")}</label>
      <textarea
        aria-describedby={noHeader || problem ? `${id}-error` : undefined}
        aria-invalid={noHeader || problem !== null || undefined}
        className="is-code"
        disabled={disabled}
        id={id}
        onBlur={() => { if (!noHeader) setDraft(null); }}
        onChange={(event) => {
          setDraft(event.target.value);
          const next = headerWithText(event.target.value);
          if (next === "" || parsePageDocument(next).header !== "") onChange(next);
        }}
        rows={16}
        spellCheck={false}
        value={text}
      />
      {noHeader || problem ? (
        <div className="page-properties-problem" id={`${id}-error`} role="alert">
          <strong>
            {noHeader ? t("properties.notHeader")
              : problem?.duplicate ? t("properties.duplicateLine", { line: problem.line, name: problem.duplicate })
                : t("properties.unreadableLine", { line: problem?.line })}
          </strong>
          <p>{t(noHeader ? "properties.notHeaderHint" : "properties.unreadableHint")}</p>
        </div>
      ) : null}
    </div>
  );
}
