import { useChat } from "../lib/chat";
import Composer from "../components/Composer";
import MessageList from "../components/MessageList";
import Home from "./Home";

/** Empty conversation => welcome screen; otherwise the thread with the composer pinned below. */
export default function Chat() {
  const { messages } = useChat();
  if (messages.length === 0) return <Home />;
  return (
    <div className="flex h-full flex-col">
      <MessageList />
      <div className="mx-auto w-full max-w-[760px] shrink-0 px-6 pb-6">
        <Composer />
      </div>
    </div>
  );
}
