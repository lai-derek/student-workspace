import { useNavigate } from "react-router";
import { useAiSettings } from "./AiConnection";
import { newChat, send } from "./conversation";

/** Hands the Assistant a request in the floating window, so the page stays open beside the reply.
 *  Without AI connected it opens the Assistant page, which explains how to connect. */
export function useAskHere() {
  const navigate = useNavigate();
  const ai = useAiSettings();
  return (ask: string, focus: Record<string, string> = {}): boolean => {
    if (ai.settings && !ai.connected) {
      void navigate("/assistant?" + new URLSearchParams({ ask }));
      return false;
    }
    newChat();
    window.dispatchEvent(new Event("open-assistant"));
    void send(ask, [], focus);
    return true;
  };
}
