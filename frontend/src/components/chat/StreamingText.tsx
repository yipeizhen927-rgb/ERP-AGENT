"use client";

import { useEffect, useRef, useState } from "react";

interface Props {
  text: string;
  speed?: number;                 
}

   
          
                                                 
                                               
   
export default function StreamingText({ text, speed = 2 }: Props) {
  const [displayedCount, setDisplayedCount] = useState(0);
  const countRef = useRef(0);
  const targetRef = useRef(0);
  const rafRef = useRef<number>(0);
  const runningRef = useRef(false);

                         
  targetRef.current = text.length;

                              
  useEffect(() => {
    if (runningRef.current) return;
    runningRef.current = true;

    const animate = () => {
      const target = targetRef.current;
      const current = countRef.current;

      if (current < target) {
                            
        const gap = target - current;
        const increment = gap > 80 ? speed * 4 : gap > 40 ? speed * 3 : gap > 15 ? speed * 2 : speed;
        countRef.current = Math.min(current + increment, target);
        setDisplayedCount(countRef.current);
      }

                         
      rafRef.current = requestAnimationFrame(animate);
    };

    rafRef.current = requestAnimationFrame(animate);

    return () => {
      runningRef.current = false;
      if (rafRef.current) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = 0;
      }
    };
  }, [speed]);

          
  useEffect(() => {
    if (text.length === 0) {
      countRef.current = 0;
      setDisplayedCount(0);
    }
  }, [text]);

                  
  if (!text) {
    return (
      <div className="flex items-center gap-1.5 py-1">
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:0ms]" />
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:150ms]" />
        <span className="typing-dot w-2 h-2 bg-blue-500 rounded-full inline-block animate-bounce [animation-delay:300ms]" />
      </div>
    );
  }

  const displayedText = text.slice(0, displayedCount);
  const isComplete = displayedCount >= text.length;

  return (
    <span className="whitespace-pre-wrap">
      {displayedText}
      {          }
      {!isComplete && (
        <span className="inline-block w-[2px] h-[1em] bg-blue-500 ml-0.5 align-middle animate-pulse" />
      )}
    </span>
  );
}
