import { useId, useState, type KeyboardEvent } from "react";

import { listPageTypes } from "../../shared/api/pages";
import { textInputLimit } from "../../shared/lib/inputPolicy";
import { DEFAULT_PAGE_TYPE, PAGE_TYPE_MAX_LENGTH } from "./pageFrontmatter";

const VISIBLE_SUGGESTIONS = 12;

/** Free text for a page type, suggesting the types this workspace already uses. */
export function PageTypeInput({
  ariaDescribedBy,
  ariaLabel,
  className,
  disabled = false,
  id,
  onChange,
  value,
  workspaceId,
}: {
  ariaDescribedBy?: string;
  ariaLabel: string;
  className?: string;
  disabled?: boolean;
  id?: string;
  onChange: (value: string) => void;
  value: string;
  workspaceId: string | null | undefined;
}) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  // The text while typing. The parent always holds a usable type.
  const [draft, setDraft] = useState<string | null>(null);
  const [types, setTypes] = useState<string[]>([]);
  const [active, setActive] = useState(-1);

  const query = draft?.trim().toLowerCase() ?? "";
  const known = types.some((type) => type.toLowerCase() === DEFAULT_PAGE_TYPE)
    ? types
    : [...types, DEFAULT_PAGE_TYPE];
  const suggestions = open
    ? known.filter((type) => type.toLowerCase().includes(query)).slice(0, VISIBLE_SUGGESTIONS)
    : [];

  function openList() {
    setOpen(true);
    if (!workspaceId) return;
    // Suggestions are optional; typing works without them.
    listPageTypes(workspaceId).then(setTypes, () => undefined);
  }

  function close() {
    setOpen(false);
    setDraft(null);
    setActive(-1);
  }

  function choose(type: string) {
    onChange(type);
    close();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openList();
      } else if (suggestions.length > 0) {
        const step = event.key === "ArrowDown" ? 1 : -1;
        const from = active < 0 && step < 0 ? 0 : active;
        setActive((from + step + suggestions.length) % suggestions.length);
      }
    } else if (event.key === "Enter") {
      event.preventDefault();
      if (suggestions[active]) choose(suggestions[active]);
      else close();
    }
  }

  return (
    <div className="chip-input">
      <input
        {...textInputLimit(PAGE_TYPE_MAX_LENGTH)}
        aria-activedescendant={suggestions[active] ? `${listId}-${active}` : undefined}
        aria-autocomplete="list"
        aria-controls={suggestions.length > 0 ? listId : undefined}
        aria-describedby={ariaDescribedBy}
        aria-expanded={suggestions.length > 0}
        aria-label={ariaLabel}
        autoComplete="off"
        className={className}
        disabled={disabled}
        id={id}
        onBlur={close}
        onChange={(event) => {
          const text = event.currentTarget.value;
          setDraft(text);
          setOpen(true);
          setActive(-1);
          onChange(text.trim() || DEFAULT_PAGE_TYPE);
        }}
        onFocus={openList}
        onKeyDown={handleKeyDown}
        role="combobox"
        type="text"
        value={draft ?? value}
      />
      {suggestions.length > 0 ? (
        <div className="chip-input-suggestions" id={listId} role="listbox">
          {suggestions.map((type, index) => (
            <button
              aria-selected={index === active}
              id={`${listId}-${index}`}
              key={type}
              onClick={() => choose(type)}
              // Keep focus in the field so choosing does not close the list first.
              onMouseDown={(event) => event.preventDefault()}
              role="option"
              tabIndex={-1}
              type="button"
            >
              {type}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
