import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import EmberField from "./EmberField";
import { useMotion } from "../lib/motion";
import { loadingMinMs } from "../lib/pagemotion";

/** First-launch screen: the real logo settles in over rising embers until the backend has answered.
 *  Never blocks: it leaves after `ready`, a short minimum time, or 8 seconds at the latest. */
export default function LoadingScreen({ ready }: { ready: boolean }) {
  const { effective, seconds } = useMotion();
  const [minDone, setMinDone] = useState(false);
  const [timedOut, setTimedOut] = useState(false);
  useEffect(() => {
    const min = setTimeout(() => setMinDone(true), loadingMinMs(effective));
    const max = setTimeout(() => setTimedOut(true), 8000);
    return () => { clearTimeout(min); clearTimeout(max); };
  }, [effective]);
  const show = !((ready && minDone) || timedOut);
  return (
    <AnimatePresence>
      {show && (
        <motion.div key="loading" role="status" aria-label="Starting ForgeAI"
          className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-ground"
          initial={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: seconds(450) }}>
          <EmberField className="absolute inset-0 h-full w-full" intensity={1} />
          <motion.img src="/brand/forgeai-logo.png" alt="" className="relative h-24 w-24 object-contain"
            initial={{ opacity: 0, scale: effective === "full" ? 0.9 : 1, y: effective === "full" ? 8 : 0 }} animate={{ opacity: 1, scale: 1, y: 0 }}
            transition={{ duration: seconds(900), ease: [0.16, 1, 0.3, 1] }} />
          <motion.p className="relative mt-6 font-display text-lg font-semibold tracking-tight"
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: seconds(350), duration: seconds(500) }}>ForgeAI</motion.p>
          <motion.p className="relative mt-1.5 text-[13px] text-mute" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ delay: seconds(700), duration: seconds(500) }}>
            {ready ? "Ready" : "Starting up\u2026"}
          </motion.p>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
