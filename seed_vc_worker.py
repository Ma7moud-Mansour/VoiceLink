"""Persistent Seed-VC GPU worker process (runs under .venv-vc)."""
import argparse
import json
import os
import sys
import time
import warnings
import wave
from pathlib import Path

warnings.simplefilter("ignore")


def emit(payload):
    print(json.dumps(payload), flush=True)


def write_pcm16_wav(path, audio_float, sample_rate=16000):
    import numpy as np

    clipped = np.clip(audio_float, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        out.writeframes(pcm.tobytes())
    return len(pcm) / sample_rate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-vc-dir", type=Path, required=True)
    parser.add_argument("--fp16", action="store_true", default=True)
    args = parser.parse_args()

    seed_vc_dir = args.seed_vc_dir.resolve()
    os.chdir(seed_vc_dir)
    sys.path.insert(0, str(seed_vc_dir))
    hf_cache = seed_vc_dir / "checkpoints" / "hf_cache"
    os.environ["HF_HUB_CACHE"] = str(hf_cache)
    if hf_cache.is_dir() and len(list(hf_cache.glob("models--*"))) >= 4:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")

    emit({"type": "status", "message": "Loading Seed-VC model (first run downloads weights ~1.5 GB)..."})

    import librosa
    import numpy as np
    import torch
    import torchaudio
    import inference as seed_inf

    load_args = argparse.Namespace(
        f0_condition=False,
        checkpoint=None,
        config=None,
        fp16=bool(args.fp16 and torch.cuda.is_available()),
    )
    loaded = seed_inf.load_models(load_args)
    model, semantic_fn, _f0_fn, vocoder_fn, campplus_model, mel_fn, mel_fn_args = loaded
    device = seed_inf.device
    fp16 = load_args.fp16
    sr = mel_fn_args["sampling_rate"]
    hop_length = 256
    max_context_window = sr // hop_length * 30
    overlap_frame_len = 16
    overlap_wave_len = overlap_frame_len * hop_length

    emit({"type": "ready", "device": str(device), "fp16": fp16})

    @torch.no_grad()
    def clone_voice(source_path, target_path, output_path, diffusion_steps=20, cfg_rate=0.7):
        started = time.monotonic()
        source_np, _ = librosa.load(str(source_path), sr=sr, mono=True)
        ref_np, _ = librosa.load(str(target_path), sr=sr, mono=True)
        if len(source_np) < sr // 4:
            raise ValueError("Recorded audio is too short to clone (speak at least 0.5 s).")
        if len(ref_np) < sr // 4:
            raise ValueError("Reference voice sample of A is too short.")

        # Cap reference at 15 s (fits easily in 4 GB VRAM) and source at 55 s.
        ref_np = ref_np[: sr * 15]
        source_np = source_np[: sr * 55]

        source_audio = torch.tensor(source_np).unsqueeze(0).float().to(device)
        ref_audio = torch.tensor(ref_np).unsqueeze(0).float().to(device)

        converted_16k = torchaudio.functional.resample(source_audio, sr, 16000)
        if converted_16k.size(-1) <= 16000 * 30:
            S_alt = semantic_fn(converted_16k)
        else:
            overlapping_time = 5
            S_alt_list = []
            buffer = None
            traversed = 0
            while traversed < converted_16k.size(-1):
                if buffer is None:
                    chunk = converted_16k[:, traversed : traversed + 16000 * 30]
                else:
                    chunk = torch.cat(
                        [buffer, converted_16k[:, traversed : traversed + 16000 * (30 - overlapping_time)]],
                        dim=-1,
                    )
                s_chunk = semantic_fn(chunk)
                S_alt_list.append(s_chunk if traversed == 0 else s_chunk[:, 50 * overlapping_time :])
                buffer = chunk[:, -16000 * overlapping_time :]
                traversed += 30 * 16000 if traversed == 0 else chunk.size(-1) - 16000 * overlapping_time
            S_alt = torch.cat(S_alt_list, dim=1)

        ori_16k = torchaudio.functional.resample(ref_audio, sr, 16000)
        S_ori = semantic_fn(ori_16k)

        mel = mel_fn(source_audio)
        mel2 = mel_fn(ref_audio)
        target_lengths = torch.LongTensor([int(mel.size(2))]).to(device)
        target2_lengths = torch.LongTensor([mel2.size(2)]).to(device)

        feat2 = torchaudio.compliance.kaldi.fbank(
            ori_16k, num_mel_bins=80, dither=0, sample_frequency=16000
        )
        feat2 = feat2 - feat2.mean(dim=0, keepdim=True)
        style2 = campplus_model(feat2.unsqueeze(0))

        cond, *_ = model.length_regulator(S_alt, ylens=target_lengths, n_quantizers=3, f0=None)
        prompt_cond, *_ = model.length_regulator(S_ori, ylens=target2_lengths, n_quantizers=3, f0=None)

        max_source_window = max_context_window - mel2.size(2)
        processed_frames = 0
        generated_chunks = []
        previous_chunk = None
        while processed_frames < cond.size(1):
            chunk_cond = cond[:, processed_frames : processed_frames + max_source_window]
            is_last_chunk = processed_frames + max_source_window >= cond.size(1)
            cat_cond = torch.cat([prompt_cond, chunk_cond], dim=1)
            with torch.autocast(device_type=device.type, dtype=torch.float16 if fp16 else torch.float32):
                vc_target = model.cfm.inference(
                    cat_cond,
                    torch.LongTensor([cat_cond.size(1)]).to(device),
                    mel2,
                    style2,
                    None,
                    int(diffusion_steps),
                    inference_cfg_rate=float(cfg_rate),
                )
                vc_target = vc_target[:, :, mel2.size(-1) :]
            vc_wave = vocoder_fn(vc_target.float()).squeeze()
            if vc_wave.dim() == 1:
                vc_wave = vc_wave[None, :]
            if processed_frames == 0:
                if is_last_chunk:
                    generated_chunks.append(vc_wave[0].cpu().numpy())
                    break
                generated_chunks.append(vc_wave[0, :-overlap_wave_len].cpu().numpy())
                previous_chunk = vc_wave[0, -overlap_wave_len:]
                processed_frames += vc_target.size(2) - overlap_frame_len
            elif is_last_chunk:
                generated_chunks.append(
                    seed_inf.crossfade(previous_chunk.cpu().numpy(), vc_wave[0].cpu().numpy(), overlap_wave_len)
                )
                break
            else:
                generated_chunks.append(
                    seed_inf.crossfade(
                        previous_chunk.cpu().numpy(),
                        vc_wave[0, :-overlap_wave_len].cpu().numpy(),
                        overlap_wave_len,
                    )
                )
                previous_chunk = vc_wave[0, -overlap_wave_len:]
                processed_frames += vc_target.size(2) - overlap_frame_len

        out_wave = np.concatenate(generated_chunks).astype(np.float32)
        if sr != 16000:
            out_wave = librosa.resample(out_wave, orig_sr=sr, target_sr=16000)
        peak = float(np.max(np.abs(out_wave))) if len(out_wave) else 0.0
        if peak > 0.98:
            out_wave = out_wave * (0.95 / peak)
        seconds = write_pcm16_wav(output_path, out_wave, sample_rate=16000)
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        return seconds, round(time.monotonic() - started, 2)

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
            if cmd.get("cmd") == "quit":
                break
            if cmd.get("cmd") == "clone":
                emit({"type": "status", "message": "Cloning M's voice into A's voice with Seed-VC..."})
                seconds, elapsed = clone_voice(
                    cmd["source"],
                    cmd["target"],
                    cmd["output"],
                    diffusion_steps=cmd.get("diffusion_steps", 20),
                    cfg_rate=cmd.get("cfg_rate", 0.7),
                )
                emit({
                    "type": "cloned",
                    "output": str(cmd["output"]),
                    "seconds": round(seconds, 2),
                    "elapsed": elapsed,
                })
        except Exception as exc:
            emit({"type": "error", "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
