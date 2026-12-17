import { createContext, useContext } from "react";

/** Lets any component jump to an item on another page (e.g. the activity card after a tool or project was created). */
export interface Nav {
  openTool: (name: string) => void; focusTool: string | null; clearToolFocus: () => void;
  openProject: (name: string) => void; focusProject: string | null; clearProjectFocus: () => void;
}
const none = () => {};
const Ctx = createContext<Nav>({ openTool: none, focusTool: null, clearToolFocus: none, openProject: none, focusProject: null, clearProjectFocus: none });
export const NavProvider = Ctx.Provider;
export const useNav = () => useContext(Ctx);
