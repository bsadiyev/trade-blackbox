// A clock for a page in the background (D134): the timers of a hidden tab drop to one a minute, those of a worker go
// on. The page sends {id, ms} and gets the id back when the time is up.
"use strict";
onmessage = (e) => { setTimeout(() => postMessage(e.data.id), e.data.ms); };
