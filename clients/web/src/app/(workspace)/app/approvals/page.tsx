export default function ApprovalsPage() {
  return (
    <div className="mx-auto h-full w-full max-w-3xl overflow-y-auto px-4 py-8 sm:px-8">
      <h1 className="text-h1 font-semibold">Approvals</h1>
      <p className="mt-2 text-body leading-6 text-muted-foreground">
        Tool approvals appear in the conversation when an agent needs
        confirmation. There is no list endpoint for pending approvals.
      </p>
    </div>
  );
}
