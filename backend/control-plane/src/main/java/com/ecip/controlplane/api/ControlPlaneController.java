package com.ecip.controlplane.api;

import com.ecip.controlplane.config.SecurityUtil;
import com.ecip.controlplane.service.ControlPlaneService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

@RestController
@CrossOrigin(origins = {"http://localhost:5173", "http://127.0.0.1:5173"})
public class ControlPlaneController {
    private final ControlPlaneService service;
    private final String intelligenceApiUrl;

    public ControlPlaneController(
            ControlPlaneService service,
            @Value("${ecip.intelligence-api.base-url}") String intelligenceApiUrl
    ) {
        this.service = service;
        this.intelligenceApiUrl = intelligenceApiUrl;
    }

    public record LoginReq(@NotBlank @Email String email, @NotBlank String password) {}
    public record RegisterReq(
            @NotBlank @Email String email,
            @NotBlank @Size(min = 6) String password,
            @NotBlank String display_name,
            @NotBlank String organization_name
    ) {}
    public record CreateWorkspaceReq(@NotBlank String name, String description) {}
    public record CreateProjectReq(@NotBlank String workspace_id, @NotBlank String name, String description) {}
    public record CreateConnectionReq(@NotBlank String provider, @NotBlank String name, String auth_type) {}

    @GetMapping("/health")
    public Map<String, Object> health() {
        return Map.of(
                "status", "ok",
                "service", "ecip-control-plane",
                "runtime", "java-21-spring-boot",
                "mode", "local",
                "intelligence_api_url", intelligenceApiUrl
        );
    }

    @GetMapping("/ready")
    public Map<String, Object> ready() {
        return Map.of("ready", true);
    }

    @PostMapping("/api/v1/auth/register")
    public ResponseEntity<Map<String, Object>> register(@Valid @RequestBody RegisterReq req) {
        return ResponseEntity.status(HttpStatus.CREATED)
                .body(service.register(req.email(), req.password(), req.display_name(), req.organization_name()));
    }

    @PostMapping("/api/v1/auth/login")
    public Map<String, Object> login(@Valid @RequestBody LoginReq req) {
        return service.login(req.email(), req.password());
    }

    @GetMapping("/api/v1/auth/me")
    public Map<String, Object> me(@RequestHeader(value = "Authorization", required = false) String auth) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return service.currentUser(claims);
    }

    @GetMapping("/api/v1/workspaces")
    public Map<String, Object> listWorkspaces(@RequestHeader(value = "Authorization", required = false) String auth) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return Map.of("items", service.listWorkspaces(claims.tenantId()));
    }

    @PostMapping("/api/v1/workspaces")
    public ResponseEntity<Object> createWorkspace(
            @RequestHeader(value = "Authorization", required = false) String auth,
            @Valid @RequestBody CreateWorkspaceReq req
    ) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return ResponseEntity.status(HttpStatus.CREATED)
                .body(service.createWorkspace(claims.tenantId(), claims.userId(), req.name(), req.description()));
    }

    @GetMapping("/api/v1/projects")
    public Map<String, Object> listProjects(@RequestHeader(value = "Authorization", required = false) String auth) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return Map.of("items", service.listProjects(claims.tenantId()));
    }

    @PostMapping("/api/v1/projects")
    public ResponseEntity<Object> createProject(
            @RequestHeader(value = "Authorization", required = false) String auth,
            @Valid @RequestBody CreateProjectReq req
    ) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return ResponseEntity.status(HttpStatus.CREATED)
                .body(service.createProject(claims.tenantId(), claims.userId(), req.workspace_id(), req.name(), req.description()));
    }

    @GetMapping("/api/v1/projects/{projectId}/connections")
    public Map<String, Object> listConnections(
            @PathVariable String projectId,
            @RequestHeader(value = "Authorization", required = false) String auth
    ) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return Map.of("items", service.listConnections(claims.tenantId(), projectId));
    }

    @PostMapping("/api/v1/projects/{projectId}/connections")
    public ResponseEntity<Object> createConnection(
            @PathVariable String projectId,
            @RequestHeader(value = "Authorization", required = false) String auth,
            @Valid @RequestBody CreateConnectionReq req
    ) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        String authType = (req.auth_type() == null || req.auth_type().isBlank()) ? "fine_grained_pat" : req.auth_type();
        return ResponseEntity.status(HttpStatus.CREATED)
                .body(service.createConnection(claims.tenantId(), claims.userId(), projectId, req.provider(), req.name(), authType));
    }

    @GetMapping("/api/v1/audit-events")
    public Map<String, Object> listAudit(@RequestHeader(value = "Authorization", required = false) String auth) {
        SecurityUtil.TokenClaims claims = service.authenticate(auth);
        return Map.of("items", service.listAuditEvents(claims.tenantId()));
    }
}
