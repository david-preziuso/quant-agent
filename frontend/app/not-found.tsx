import Link from "next/link";

export default function NotFound() {
  return (
    <div className="space-y-4 py-16 text-center">
      <h1 className="text-2xl font-semibold text-ink-100">Not found</h1>
      <p className="text-sm text-ink-400">
        That resource does not exist or is no longer available.
      </p>
      <Link href="/" className="inline-block text-sm text-accent hover:underline">
        Back to research brief
      </Link>
    </div>
  );
}
