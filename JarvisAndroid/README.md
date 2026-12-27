# J.A.R.V.I.S. Android (Ultra-Compact & Low-End Friendly APK)

A standalone, ultra-lightweight native Android version of **J.A.R.V.I.S.** in `JarvisAndroid/`, leaving the Windows laptop version untouched.

## Low-End Device Optimizations
- **Wide Compatibility:** Supports **Android 5.0 (API 21) through Android 16+**, signed with both v1 (JAR) and v2 APK signatures.
- **Tiny Size (~34 KB APK):** Uses pure Android SDK APIs with zero third-party dependencies, vector icons, and R8 code/resource shrinking.
- **Low-RAM & Low-GPU Friendly:** Zero per-frame shader allocations in `ArcReactorView`, adaptive frame-rate throttling on low-RAM / Android Go devices (`<= 2.5 GB` RAM), and a 35-card cap on transcript views.
- **Graceful Fallbacks:** Falls back to the system voice dialog if inline `SpeechRecognizer` is missing on stripped ROMs, plus built-in `MediaPlayer` fallback for offline songs.

## How to Download & Install on Your Phone

### Option 1: Download Over Wi-Fi (No Cable Needed)
1. Make sure your laptop and phone are on the same Wi-Fi network.
2. In PowerShell on your laptop, start a temporary download server:
   ```powershell
   cd C:\VS_Code\Internship\Jarvis\JarvisAndroid
   C:\VS_Code\Internship\Jarvis\.venv\Scripts\python.exe -m http.server 8000
   ```
3. Check your laptop's Wi-Fi IPv4 address (`ipconfig`), then open `http://<YOUR-LAPTOP-IP>:8000/jarvis-android.apk` in Chrome on your phone.
4. Tap the downloaded `jarvis-android.apk` file → allow **"Install unknown apps"** if prompted → tap **Install**.

### Option 2: Quick Share / USB Cable
- Send `C:\VS_Code\Internship\Jarvis\JarvisAndroid\jarvis-android.apk` to your phone via **Quick Share**, WhatsApp/Telegram to yourself, Google Drive, or USB cable (`Downloads` folder), then tap the `.apk` on your phone to install.

### Option 3: USB Debugging (`adb`)
```powershell
& "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe" install -r "C:\VS_Code\Internship\Jarvis\JarvisAndroid\jarvis-android.apk"
```

## First-Time Setup
1. Open **J.A.R.V.I.S.** on your phone.
2. Tap the gear button (**⚙**) in the top-right corner and paste your Gemini API key.
3. Tap the **Arc Reactor** to speak, toggle **WAKE: ON** for hands-free `"Jarvis"` listening, or type commands in the bottom bar.
