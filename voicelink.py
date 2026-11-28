"""VoiceLink desktop endpoint and endpoint-key generator."""
import argparse
import array
import csv
import hashlib
import os
import queue
import socket
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from relay import close_socket
from voice_protocol import handshake, make_wav, read_frame, samples, send_frame

GREEN = "#086143"
PAPER = "#f8f6ed"


def audio_device():
    try:
        import sounddevice
        return sounddevice
    except (ImportError, OSError) as exc:
        raise RuntimeError("Install sounddevice and check your audio device") from exc


class App:
    def __init__(self, root):
        self.root = root
        root.title("VoiceLink | Encrypted voice notes")
        root.geometry("1040x620")
        root.configure(bg=PAPER)
        self.events = queue.Queue()
        self.sock = self.session = self.wav = self.capture = None
        self.connecting = False
        self.lock = threading.Lock()
        self.pending = {}
        self.notes = []
        self.metrics = []
        self.generation = 0
        self.state = tk.StringVar(value="Offline")
        self.feedback = tk.StringVar(value="Record a minute or open a WAV file.")
        self.layer = tk.StringVar(value="1   AES-256-GCM      →      2   ChaCha20-Poly1305      →      3   XSalsa20-Poly1305")
        top = ttk.Frame(root, padding=12)
        top.pack(fill="x")
        ttk.Label(top,text="▮ VoiceLink",font=("Arial",22,"bold"),foreground=GREEN).pack(side="left")
        ttk.Label(top,textvariable=self.state).pack(side="right")
        bar = ttk.Frame(root,padding=8)
        bar.pack(fill="x")
        ttk.Label(bar,text="Relay IP").pack(side="left")
        self.host = ttk.Entry(bar,width=17)
        self.host.insert(0,"127.0.0.1")
        self.host.pack(side="left")
        self.port = ttk.Entry(bar,width=6)
        self.port.insert(0,"4180")
        self.port.pack(side="left")
        self.role = ttk.Combobox(bar,values=["A","B"],state="readonly",width=3)
        self.role.current(0)
        self.role.pack(side="left")
        ttk.Button(bar,text="Connect with key…",command=self.connect).pack(side="left")
        ttk.Button(bar,text="Disconnect",command=self.disconnect).pack(side="left")
        left = ttk.Frame(root,padding=14)
        left.pack(side="left",fill="both",expand=True)
        right = ttk.Frame(root,padding=12)
        right.pack(side="right",fill="both")
        ttk.Label(left,text="Voice recorder",font=("Arial",22,"bold")).pack(anchor="w")
        self.canvas = tk.Canvas(left,bg="#083c2e",height=175,highlightthickness=0)
        self.canvas.pack(fill="x",pady=10)
        self.canvas.bind("<Configure>",lambda _:self.draw())
        self.mic = ttk.Combobox(left,values=["Default microphone"],state="readonly")
        self.mic.set("Default microphone")
        self.mic.pack(fill="x")
        self.mic.bind("<Button-1>",self.devices)
        buttons = ttk.Frame(left)
        buttons.pack(pady=8)
        for label, callback in [("Record",self.record),("Stop",self.stop),("Open WAV",self.load),("Preview",lambda:self.play(self.wav)),("Encrypt & send",self.send)]:
            ttk.Button(buttons,text=label,command=callback).pack(side="left")
        ttk.Label(left,textvariable=self.feedback,wraplength=500).pack(anchor="w",pady=7)
        ttk.Label(left,text="Encryption layers",font=("Arial",14,"bold")).pack(anchor="w",pady=8)
        ttk.Label(left,textvariable=self.layer,wraplength=520).pack(anchor="w")
        ttk.Label(right,text="Conversation",font=("Arial",20,"bold")).pack(anchor="w")
        self.history = tk.Listbox(right,width=35,height=13)
        self.history.pack(fill="both",expand=True,pady=8)
        ttk.Button(right,text="Play selected note",command=self.play_selected).pack(fill="x")
        ttk.Button(right,text="Voice Journey",command=self.journey).pack(fill="x")
        ttk.Button(right,text="Export evidence CSV",command=self.export).pack(fill="x")
        for key,fn in [("r",self.record),("s",self.stop),("p",lambda:self.play(self.wav)),("Return",self.send)]:
            root.bind("<Control-"+key+">",lambda _,f=fn:f())
        root.protocol("WM_DELETE_WINDOW",self.quit)
        root.after(60,self.poll)

    def draw(self):
        c = self.canvas
        c.delete("all")
        w = max(1,c.winfo_width())
        if self.wav:
            pcm = array.array("h",samples(self.wav))
            step = max(1,len(pcm)//100)
            for i in range(min(100,len(pcm))):
                block = pcm[i*step:(i+1)*step]
                h = max(1,max(map(abs,block),default=0)*55/32768)
                c.create_line(i*w/100,98-h,i*w/100,98+h,fill="#88df98",width=3)
            title = f"{len(pcm)/16000:.1f} s   •   Ready to preview"
        else:
            title = "Input waveform"
        c.create_text(16,20,text=title,anchor="w",fill="white",font=("Arial",13))

    def devices(self,event=None):
        try:
            self.mic["values"] = ["Default microphone"]+[f"{i} | {d['name']}" for i,d in enumerate(audio_device().query_devices()) if d["max_input_channels"]]
        except Exception as exc:
            self.feedback.set(str(exc))

    def record(self):
        if self.capture: return
        data = bytearray()
        try:
            index = self.mic.get().split(" | ")[0]
            def callback(indata,frames,timing,status):
                room = 1920000-len(data)
                if room > 0: data.extend(bytes(indata)[:room])
            stream = audio_device().RawInputStream(samplerate=16000,channels=1,dtype="int16",device=int(index) if index.isdigit() else None,callback=callback)
            stream.start()
            self.capture = stream,data
            self.feedback.set("Recording… (automatically stops at one minute)")
            self.root.after(60000,lambda:self.stop() if self.capture and self.capture[0] is stream else None)
        except Exception as exc: self.feedback.set(str(exc))

    def stop(self):
        if not self.capture: return
        stream,data = self.capture
        self.capture = None
        try:
            stream.stop()
            stream.close()
            self.wav = make_wav(bytes(data))
            self.draw()
            self.feedback.set("Recording ready." if any(data) else "Silent recording. Check the microphone.")
        except Exception as exc: self.feedback.set(str(exc))

    def load(self):
        name = filedialog.askopenfilename(filetypes=[("WAV","*.wav")])
        if not name: return
        try:
            with open(name,"rb") as f: wav = f.read(4*1024*1024+1)
            if len(wav)>4*1024*1024: raise ValueError("WAV too large")
            samples(wav)
            self.wav = wav
            self.draw()
            self.feedback.set("WAV ready.")
        except Exception as exc: self.feedback.set(str(exc))

    def play(self,wav):
        if not wav: return
        def run():
            try:
                pcm = samples(wav)
                with audio_device().RawOutputStream(samplerate=16000,channels=1,dtype="int16") as out: out.write(pcm)
            except Exception as exc: self.events.put(("notice",0,str(exc)))
        threading.Thread(target=run,daemon=True).start()

    def connect(self):
        if self.connecting or self.sock: return
        keyfile = filedialog.askopenfilename(title="Choose the endpoint key")
        if not keyfile: return
        try:
            master = Path(keyfile).read_bytes()
            if len(master)!=32: raise ValueError("Select a 32-byte endpoint key")
            address = self.host.get(),int(self.port.get())
            role = self.role.get().encode()
        except Exception as exc:
            self.feedback.set(str(exc)); return
        self.generation += 1
        gen = self.generation
        self.connecting = True
        self.state.set("Waiting for peer")
        def run():
            sock = None
            try:
                sock = socket.create_connection(address,timeout=30)
                session = handshake(sock,role,master)
                sock.settimeout(None)
                self.events.put(("online",gen,(sock,session)))
                while True:
                    record = read_frame(sock)
                    try: kind,mid,body,stats = session.open(record)
                    except ValueError as exc:
                        self.events.put(("reject",gen,str(exc))); continue
                    if kind == b"V":
                        with self.lock: send_frame(sock,session.seal(b"K",mid,b"verified")[0])
                        self.events.put(("voice",gen,(mid,body,stats)))
                    else: self.events.put(("ack",gen,mid))
            except (EOFError,OSError,ValueError) as exc: self.events.put(("offline",gen,str(exc)))
            finally:
                if sock: close_socket(sock)
        threading.Thread(target=run,daemon=True).start()

    def send(self):
        if not self.wav or not self.session:
            self.feedback.set("Connect and record or import a note first."); return
        mid = os.urandom(16)
        session,sock,wav,gen = self.session,self.sock,self.wav,self.generation
        self.pending[mid] = time.monotonic()
        self.add(mid,"You · awaiting ACK",wav)
        def run():
            try:
                with self.lock:
                    record,stats = session.seal(b"V",mid,wav)
                    send_frame(sock,record)
                self.events.put(("stats",gen,(mid,stats)))
            except Exception as exc: self.events.put(("offline",gen,str(exc)))
        threading.Thread(target=run,daemon=True).start()

    def add(self,mid,label,wav):
        self.notes.append((mid,wav))
        self.history.insert("end",label+"  "+mid.hex()[:8])

    def label(self,mid,text):
        for i,(key,_) in enumerate(self.notes):
            if key==mid:
                self.history.delete(i)
                self.history.insert(i,text+"  "+mid.hex()[:8])
                break

    def poll(self):
        while not self.events.empty():
            kind,gen,value = self.events.get()
            if kind=="notice": self.feedback.set(value); continue
            if gen!=self.generation:
                if kind=="online": close_socket(value[0])
                continue
            if kind=="online":
                self.sock,self.session=value
                self.connecting=False
                self.state.set("Peer connected")
            elif kind=="offline":
                self.disconnect()
                self.feedback.set(value)
            elif kind=="reject":
                self.add(os.urandom(16),"Rejected · "+value,None)
            elif kind=="voice":
                mid,wav,stats=value
                self.add(mid,"Peer · verified",wav)
                self.log(mid,stats)
            elif kind=="stats": self.log(*value)
            elif kind=="ack" and value in self.pending:
                elapsed=(time.monotonic()-self.pending.pop(value))*1000
                self.metrics.append((value.hex(),"Verified ACK",0,0,elapsed))
                self.label(value,"You · delivered")
        for mid,start in list(self.pending.items()):
            if time.monotonic()-start>30:
                self.pending.pop(mid)
                self.label(mid,"You · unconfirmed")
        self.root.after(60,self.poll)

    def log(self,mid,stats):
        self.metrics.extend((mid.hex(),*row) for row in stats)

    def selected(self):
        which=self.history.curselection()
        return self.notes[which[0]] if which else (None,None)

    def play_selected(self):
        self.play(self.selected()[1])

    def journey(self):
        mid,wav=self.selected()
        if mid:
            rows=[f"{stage}: {a} → {b} bytes, {ms:.3f} ms" for key,stage,a,b,ms in self.metrics if key==mid.hex()]
            if wav: rows.append("WAV SHA-256: "+hashlib.sha256(wav).hexdigest())
            messagebox.showinfo("Voice Journey","\n".join(rows) or "No verified measurements for this note.")

    def export(self):
        if not self.metrics: return
        if not messagebox.askokcancel("Review export",f"{len(self.metrics)} timing rows. Columns: message ID, stage, byte counts and elapsed time."): return
        path=filedialog.asksaveasfilename(defaultextension=".csv")
        if path:
            with open(path,"w",newline="",encoding="utf-8") as f:
                writer=csv.writer(f)
                writer.writerow(["message_id","stage","input_bytes","output_bytes","elapsed_ms"])
                writer.writerows(self.metrics)

    def disconnect(self):
        self.generation+=1
        if self.sock: close_socket(self.sock)
        self.sock=self.session=None
        self.connecting=False
        for mid in self.pending: self.label(mid,"You · unconfirmed")
        self.pending.clear()
        self.state.set("Offline")

    def quit(self):
        self.disconnect()
        self.stop()
        self.root.destroy()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--new-key",metavar="PATH")
    args=parser.parse_args()
    if args.new_key:
        with open(os.open(args.new_key,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"wb") as f:
            f.write(os.urandom(32))
    else:
        root=tk.Tk()
        App(root)
        root.mainloop()
