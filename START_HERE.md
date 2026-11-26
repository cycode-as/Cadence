# 🚀 HOW TO START & TEST THE FRONTEND

## ✅ FIXED - Server Now Works!

The internal server errors have been fixed:
- ✅ Removed UTF-8 BOM from _shared.json
- ✅ Fixed navbar template closing tags

## 📝 Quick Start

### Step 1: Start the Server

Open PowerShell and run:

```powershell
cd C:\CADENCE
.\.venv\Scripts\python.exe -m uvicorn frontend.dev_server:app --reload --port 8001
```

**You should see:**
```
INFO:     Uvicorn running on http://127.0.0.1:8001
INFO:     Application startup complete.
```

### Step 2: Open in Browser

Go to: **http://localhost:8001**

## 🧪 Quick Test Checklist

| URL | Role | What to Check |
|-----|------|---------------|
| http://localhost:8001 | GUEST | Guest header with public links |
| http://localhost:8001/dev | ANY | Dev hub with 7 role cards |
| http://localhost:8001/parent | PARENT | 2 children cards |
| http://localhost:8001/parent/consents | PARENT | Consent request with modal |
| http://localhost:8001/camps/atc-2026-dehradun | CADET | **OpenStreetMap + Google Maps link** |
| http://localhost:8001/cadets/usr-arjun-singh-2026-0142/academics | ANO | CGPA chart |
| http://localhost:8001/cadets/usr-kavya-singh-2025-0211/rank | ANO | Promote/demote forms |
| http://localhost:8001/exam-resources | GUEST | 21 resources |

## 🎯 Key Features to Test

### 1. Camp with Map
- Go to: http://localhost:8001/camps/atc-2026-dehradun
- **Look for:** OpenStreetMap iframe showing Dehradun
- **Click:** "Open in Google Maps" button

### 2. Parent Portal
- Switch role to PARENT (use Dev Hub)
- **Dashboard:** 2 children (Arjun 19, Kavya 17)
- **Consents:** Click consent → Approve modal
- **Sharing:** Visibility matrix with radios

### 3. Rank Management
- Switch to ANO
- Go to: http://localhost:8001/cadets/usr-kavya-singh-2025-0211/rank
- **Click "Promote"** → Form appears
- **See:** Readiness checklist with ✓/✗

### 4. Academic Charts
- As ANO: http://localhost:8001/cadets/usr-arjun-singh-2026-0142/academics
- **See:** CGPA trend chart (Chart.js)

### 5. Role Guards
- As GUEST: Try http://localhost:8001/dashboard/ano
- **Should see:** 403 Forbidden page

## 🛠️ If Still Having Issues

1. **Check Python path:**
   ```powershell
   .\.venv\Scripts\python.exe --version
   ```

2. **Reinstall dependencies:**
   ```powershell
   .\.venv\Scripts\pip.exe install -r requirements.txt
   ```

3. **Check port 8001 is free:**
   ```powershell
   netstat -ano | findstr :8001
   ```

4. **Clear browser cache:** Ctrl+Shift+R

## ✅ All Fixed!

The errors were:
1. ❌ UTF-8 BOM in _shared.json → ✅ Fixed
2. ❌ Missing {% endif %} in navbar.html → ✅ Fixed

**Server should now start successfully!**

---

**Last commit:** d813800 - "fix: remove BOM, fix navbar closing tags"
