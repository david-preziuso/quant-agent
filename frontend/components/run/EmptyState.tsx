interface EmptyStateProps {
  title: string;
  description?: string;
  className?: string;
}

export function EmptyState({ title, description, className = "" }: EmptyStateProps) {
  return (
    <div className={`rounded-lg border border-dashed border-ink-700/80 px-4 py-6 ${className}`}>
      <p className="text-sm text-ink-300">{title}</p>
      {description ? (
        <p className="mt-1.5 max-w-md text-xs leading-relaxed text-ink-500">
          {description}
        </p>
      ) : null}
    </div>
  );
}
