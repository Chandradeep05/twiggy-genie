import { ConversationWorkspace } from "@/components/chat/ConversationWorkspace";

export default async function ConversationPage({
  params,
}: {
  params: Promise<{ conversationId: string }>;
}) {
  const { conversationId } = await params;
  return <ConversationWorkspace initialConversationId={conversationId} />;
}
