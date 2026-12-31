import { SSEEvent } from "./types";

   
           
                       
   
export class SSEParser {
  private buffer: string = "";

     
                       
     
  parse(chunk: string): SSEEvent[] {
    this.buffer += chunk;
    const events: SSEEvent[] = [];
    const lines = this.buffer.split("\n");

                    
    this.buffer = lines.pop() || "";

    let currentEvent = "";
    let currentData = "";

    for (const line of lines) {
      if (line.startsWith("event:")) {
        currentEvent = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        currentData = line.slice(5).trim();
      } else if (line === "" && currentEvent && currentData) {
                   
        try {
          const parsed = JSON.parse(currentData);
          const event: SSEEvent = { type: currentEvent, ...parsed };
          events.push(event);
        } catch {
                               
          if (currentEvent === "token") {
            events.push({
              type: "token",
              content: currentData,
              source: "main",
            });
          }
        }
        currentEvent = "";
        currentData = "";
      }
    }

    return events;
  }

  reset(): void {
    this.buffer = "";
  }
}
