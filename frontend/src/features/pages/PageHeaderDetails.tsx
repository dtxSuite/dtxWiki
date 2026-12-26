import { useMemo } from "react";
import { useTranslation } from "react-i18next";

import { headerFields, headerProperties, parsePageDocument, type HeaderDisplay } from "./pageFrontmatter";

/** The page's own summary, shown under its title. */
export function PageDescription({ body }: { body: string }) {
  const description = useMemo(() => headerFields(parsePageDocument(body).header).description, [body]);
  return description ? <p className="reader-description">{description}</p> : null;
}

/** Every header value that has no place of its own on the page. */
export function PageProperties({ body }: { body: string }) {
  const { t } = useTranslation("pages");
  const { problem, properties } = useMemo(() => {
    const { header } = parsePageDocument(body);
    return { problem: headerFields(header).problem, properties: headerProperties(header) };
  }, [body]);
  if (problem) return <p className="reader-properties-problem">{t("properties.unreadable", { line: problem.line })}</p>;
  if (properties.length === 0) return null;
  return (
    <details className="reader-properties">
      <summary>
        <strong>{t("properties.title")}</strong> {t("properties.count", { count: properties.length })}
      </summary>
      <PropertyFields fields={properties.map((entry) => [entry.key, entry.display])} />
    </details>
  );
}

function PropertyFields({ fields }: { fields: Array<[string, HeaderDisplay]> }) {
  return (
    <dl>
      {fields.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd><PropertyValue value={value} /></dd>
        </div>
      ))}
    </dl>
  );
}

function PropertyValue({ value }: { value: HeaderDisplay }) {
  if (typeof value === "string") {
    return /^https?:\/\/\S+$/i.test(value)
      ? <a href={value} rel="noopener noreferrer" target="_blank">{value}</a>
      : <>{value || "—"}</>;
  }
  if ("fields" in value) return value.fields.length > 0 ? <PropertyFields fields={value.fields} /> : <>—</>;
  if (value.items.length === 0) return <>—</>;
  if (value.items.every((item) => typeof item === "string" && item.length <= 40)) return <>{value.items.join(", ")}</>;
  return <ol>{value.items.map((item, index) => <li key={index}><PropertyValue value={item} /></li>)}</ol>;
}
