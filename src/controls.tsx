import { useId, type ReactNode } from "react";
import { ChevronRight } from "lucide-react";
import { Button } from "./components/ui/button";
import { Checkbox } from "./components/ui/checkbox";
import { CollapsibleTrigger } from "./components/ui/collapsible";

export function CheckRow({ children, label, checked, indeterminate, disabled, onChange, className = "" }: {
  children: ReactNode;
  label?: string;
  checked: boolean;
  indeterminate?: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
  className?: string;
}) {
  const id = useId();
  return (
    <div className={`check-row ${className}`}>
      <Checkbox
        id={id}
        className="after:inset-0"
        aria-label={label}
        checked={checked}
        indeterminate={indeterminate}
        disabled={disabled}
        onCheckedChange={onChange}
      />
      <label htmlFor={id} className="flex min-h-9 min-w-0 flex-1 items-center pr-2">{children}</label>
    </div>
  );
}

export function Disclosure({ children, label, setup }: { children?: ReactNode; label?: string; setup?: boolean }) {
  return (
    <CollapsibleTrigger
      aria-label={label}
      data-setup-trigger={setup ? "" : undefined}
      render={<Button type="button" variant="ghost" className="disclosure group/disclosure" />}
    >
      <ChevronRight className="size-4 transition-transform group-aria-expanded/disclosure:rotate-90" />
      {children}
    </CollapsibleTrigger>
  );
}
