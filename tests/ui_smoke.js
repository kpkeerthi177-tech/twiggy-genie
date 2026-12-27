// Clicks through the UI against a running API. Needs: npm i jsdom
const {JSDOM}=require("jsdom");
const wait=()=>new Promise(r=>setTimeout(r,500));
(async()=>{
 const dom=await JSDOM.fromURL("http://127.0.0.1:8000/ui/",{runScripts:"dangerously",beforeParse(w){w.fetch=(u,o)=>fetch(new URL(u,w.location.href),o)}});
 const d=dom.window.document; await wait();
 const click=async t=>{const b=[...d.querySelectorAll("button")].find(b=>b.textContent===t);if(!b)throw Error("missing button "+t);b.click();await wait();console.log("ok",t,d.getElementById("msg").textContent)};
 const fill=(l,v)=>d.querySelector(`[aria-label="${l}"]`).value=v;
 const email=`ui${Date.now()}@x.com`;fill("Name","Ui");fill("Email",email);fill("Password (8+ characters)","password123");
 await click("Sign up");
 await click("Meghana Foods"); await click("South Spice"); await click("Search"); await click("Add to cart");
 await click("Cart"); await click("Remove"); await click("Browse"); await click("Add to cart"); await click("Cart"); await click("Clear cart");
 if(!d.body.textContent.includes("cart is empty"))throw Error("not cleared");
 await click("Browse"); for(const b of [...d.querySelectorAll("button")].filter(b=>b.textContent==="Add to cart"))for(let i=0;i<4;i++){b.click();await wait()}
 await click("Cart"); await click("Review order");
 await click("Confirm and place order"); if(!d.getElementById("msg").textContent.includes("password"))throw Error("approval not enforced");
 fill("Re-enter your password","wrong"); await click("Confirm and place order"); if(!d.getElementById("msg").textContent.includes("incorrect"))throw Error("wrong password accepted");
 fill("Re-enter your password","password123"); await click("Confirm and place order"); await click("Cancel order");
 for(const t of ["Browse","Search","Add to cart","Cart","+","−","Review order","Confirm and place order"])await click(t);
 await click("Cancel order"); if(!d.body.textContent.includes("CANCELLED"))throw Error("not cancelled");
 for(const t of ["Profile","Save","Chat"])await click(t);
 fill("e.g. veg food under ₹200","veg food under 100"); await click("Send");
 if(!d.body.textContent.includes("Idli Sambar"))throw Error("fallback search failed"); await click("Clear chat"); await click("Log out");
 fill("Email",email);fill("Password (8+ characters)","password123"); await click("Log in");
 if(!d.body.textContent.includes("Log out"))throw Error("login failed");
 dom.window.close();process.exit(0);
})().catch(e=>{console.error(e.message);process.exit(1)});
