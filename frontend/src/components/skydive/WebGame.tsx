import {useEffect, useRef, useState} from "react";
import type { GestureRecognizer } from "@mediapipe/tasks-vision";
import wasmLoaderPath from "@mediapipe/tasks-vision/vision_wasm_internal.js?url";
import wasmBinaryPath from "@mediapipe/tasks-vision/vision_wasm_internal.wasm?url";

const moves = ["Rock", "Paper", "Scissors"];
export function WebGame() {
  const video = useRef<HTMLVideoElement>(null);
  const model = useRef<GestureRecognizer>();
  const active = useRef(false);
  const camera = useRef<MediaStream>();
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(false);
  const [ready, setReady] = useState(false);
  const [score, setScore] = useState([0,0]);
  function stop() {
    camera.current?.getTracks().forEach(track=>track.stop());
    camera.current = undefined;
    model.current?.close();
    model.current = undefined;
    setReady(false);
  }
  useEffect(()=>{
    active.current = true;
    return () => { active.current = false; stop(); };
  },[]);
  async function start() {
    setLoading(true);
    setStatus("Loading hand recognition…");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({video:true,audio:false});
      if (!active.current) {stream.getTracks().forEach(t=>t.stop()); return;}
      camera.current = stream;
      video.current!.srcObject = stream;
      const {GestureRecognizer} = await import("@mediapipe/tasks-vision");
      const recognizer = await GestureRecognizer.createFromOptions({wasmLoaderPath, wasmBinaryPath}, {
        baseOptions:{modelAssetPath:"https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task"},
        runningMode:"IMAGE",
      });
      if(!active.current) {recognizer.close(); return;}
      model.current = recognizer;
      setReady(true);
      setStatus("Hold up a fist, open palm or V sign and select Read hand.");
    } catch {
      stop();
      setStatus("Camera or hand recognition unavailable. You can play with the buttons.");
    } finally {setLoading(false);}
  }
  function play(move: number) {
    const other = Math.floor(Math.random()*3);
    if (move === -1) {
      try {
        const gesture = model.current?.recognize(video.current!).gestures[0]?.[0];
        if (gesture && gesture.score >= 0.65) move = ["Closed_Fist","Open_Palm","Victory"].indexOf(gesture.categoryName);
      } catch { /* No readable frame. */ }
      if (move === -1) return setStatus("I couldn’t read your hand. Try again with one hand in view.");
    }
    const win = (move+3-other)%3 === 1;
    if (move!==other) setScore(([you,bot])=>[you+Number(win),bot+Number(!win)]);
    setStatus(moves[move]+" vs "+moves[other]+" · "+(move===other?"Draw":win?"You win!":"Skydive wins"));
  }
  return <>
    <div className="sd-line">Rock, paper, scissors <b>You {score[0]} · Skydive {score[1]}</b></div>
    <video className="w-full max-h-72 rounded-xl -scale-x-100" muted autoPlay playsInline hidden={!ready} ref={video}/>
    <p role="status">{status || "Pick a move or use your camera. Hand recognition runs in this browser."}</p>
    <div className="flex gap-3 flex-wrap">
      {moves.map((m,i)=><button className="sd-primary" key={m} onClick={()=>play(i)}>{m}</button>)}
      {ready && <button className="sd-primary" onClick={()=>play(-1)}>Read hand</button>}
      <button disabled={loading} onClick={ready?()=>{stop();setStatus("");}:start}>{ready?"Stop camera":"Use camera"}</button>
    </div>
  </>;
}
