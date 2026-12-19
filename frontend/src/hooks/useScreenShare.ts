import {useEffect, useRef, useState} from "react";

// The browser picker is the only capture path on the public site, even after pairing.
export function useScreenShare() {
  const ref = useRef<MediaStream>();
  const alive = useRef(false);
  const [stream, setStream] = useState<MediaStream>();
  const [problem,setProblem] = useState("");
  const [pending,setPending] = useState(false);
  function stop() {
    ref.current?.getTracks().forEach(t=>t.stop());
    ref.current = undefined;
    setStream(undefined);
  }
  useEffect(()=>{
    alive.current = true;
    return ()=>{alive.current = false; ref.current?.getTracks().forEach(t=>t.stop());};
  },[]);
  async function toggle() {
    if(pending) return;
    if(ref.current) return stop();
    setProblem("");
    if(!navigator.mediaDevices?.getDisplayMedia) return setProblem("Screen sharing needs a supported desktop browser.");
    setPending(true);
    try {
      const media = await navigator.mediaDevices.getDisplayMedia({video:true,audio:false});
      if(!alive.current){media.getTracks().forEach(t=>t.stop());return;}
      media.getVideoTracks()[0].onended = stop;
      ref.current = media;
      setStream(media);
    } catch { setProblem("Screen sharing cancelled or blocked."); }
    finally {setPending(false);}
  }
  return {stream, toggle, problem, pending};
}
