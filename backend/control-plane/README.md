# ECIP Control Plane (Java 21 + Spring Boot 3.3.5)

Implements the **Control Plane** per **TADD ADR-001** (local-first, no cloud deployment):
- Auth (`register`, `login`, `me`) with PBKDF2-HMAC-SHA256 hashing & HMAC-SHA256 tokens
- Organization → Workspace → Project CRUD with strict tenant isolation
- Source connector registry (`secret_ref` only — never plaintext credentials)
- Audit event logging
- Structured JSON logging (`logback-spring.xml`) + `X-Correlation-ID` filter
- Global `@RestControllerAdvice` exception handler returning TADD Appendix A.4 `ErrorEnvelope`
- Local H2 database in PostgreSQL compatibility mode (ready to swap to PostgreSQL via env vars)
- JUnit 5 + MockMvc tests with **JaCoCo 85%+ line coverage gate**

## Run Locally (PowerShell)
```powershell
$env:JAVA_HOME = "C:\Program Files\Java\jdk-21.0.12.1"
$env:PATH = "$env:JAVA_HOME\bin;$env:PATH"
cd backend\control-plane
..\..\.tools\apache-maven-3.9.9\bin\mvn.cmd spring-boot:run
```

## Run Tests + JaCoCo 85% Coverage Gate
```powershell
..\..\.tools\apache-maven-3.9.9\bin\mvn.cmd verify
```
Coverage HTML report: `target/site/jacoco/index.html`
