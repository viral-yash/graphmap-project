package com.ecip.controlplane.service;

import com.ecip.controlplane.config.ApiException;
import com.ecip.controlplane.config.SecurityUtil;
import com.ecip.controlplane.domain.*;
import com.ecip.controlplane.repo.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;

@Service
public class ControlPlaneService {
    private static final Logger log = LoggerFactory.getLogger(ControlPlaneService.class);

    private final OrganizationRepository orgRepo;
    private final AppUserRepository userRepo;
    private final WorkspaceRepository workspaceRepo;
    private final ProjectRepository projectRepo;
    private final SourceConnectionRepository connRepo;
    private final AuditEventRepository auditRepo;
    private final SecurityUtil securityUtil;

    public ControlPlaneService(
            OrganizationRepository orgRepo,
            AppUserRepository userRepo,
            WorkspaceRepository workspaceRepo,
            ProjectRepository projectRepo,
            SourceConnectionRepository connRepo,
            AuditEventRepository auditRepo,
            SecurityUtil securityUtil
    ) {
        this.orgRepo = orgRepo;
        this.userRepo = userRepo;
        this.workspaceRepo = workspaceRepo;
        this.projectRepo = projectRepo;
        this.connRepo = connRepo;
        this.auditRepo = auditRepo;
        this.securityUtil = securityUtil;
    }

    public SecurityUtil.TokenClaims authenticate(String authorizationHeader) {
        if (authorizationHeader == null || !authorizationHeader.toLowerCase().startsWith("bearer ")) {
            throw new ApiException("UNAUTHENTICATED", "Missing or invalid Bearer token.", HttpStatus.UNAUTHORIZED);
        }
        String raw = authorizationHeader.substring(7).trim();
        SecurityUtil.TokenClaims claims = securityUtil.verifyToken(raw);
        if (claims == null) {
            throw new ApiException("INVALID_TOKEN", "Token expired or invalid.", HttpStatus.UNAUTHORIZED);
        }
        return claims;
    }

    @Transactional
    public Map<String, Object> register(String email, String password, String displayName, String orgName) {
        String normEmail = email.trim().toLowerCase();
        if (userRepo.findByEmailNormalized(normEmail).isPresent()) {
            throw new ApiException("EMAIL_EXISTS", "Email already registered.", HttpStatus.CONFLICT);
        }
        String orgId = "org_" + shortId();
        String userId = "usr_" + shortId();
        String wsId = "ws_" + shortId();
        String projId = "proj_" + shortId();
        String slug = orgName.trim().toLowerCase().replaceAll("\\s+", "-") + "-" + shortId().substring(0, 4);

        orgRepo.save(new Organization(orgId, orgName.trim(), slug));
        AppUser user = userRepo.save(new AppUser(
                userId, normEmail, displayName.trim(), securityUtil.hashPassword(password), orgId, "Owner"));
        workspaceRepo.save(new Workspace(wsId, orgId, "Default Workspace", "Initial workspace"));
        projectRepo.save(new Project(projId, orgId, wsId, "Default Project", "First ECIP project"));
        recordAudit(orgId, userId, "auth.register", "organization", orgId);

        String token = securityUtil.createToken(userId, orgId, "Owner");
        log.info("organization_registered tenant_id={}", orgId);
        return Map.of(
                "access_token", token,
                "token_type", "bearer",
                "default_project_id", projId,
                "user", toUserMap(user, orgName.trim())
        );
    }

    public Map<String, Object> login(String email, String password) {
        String normEmail = email.trim().toLowerCase();
        AppUser user = userRepo.findByEmailNormalized(normEmail)
                .orElseThrow(() -> new ApiException("INVALID_CREDENTIALS", "Invalid email or password.", HttpStatus.UNAUTHORIZED));
        if (!securityUtil.verifyPassword(password, user.getPasswordHash())) {
            throw new ApiException("INVALID_CREDENTIALS", "Invalid email or password.", HttpStatus.UNAUTHORIZED);
        }
        String orgName = orgRepo.findById(user.getTenantId()).map(Organization::getName).orElse("");
        String token = securityUtil.createToken(user.getId(), user.getTenantId(), user.getRole());
        recordAudit(user.getTenantId(), user.getId(), "auth.login", "user", user.getId());
        return Map.of("access_token", token, "token_type", "bearer", "user", toUserMap(user, orgName));
    }

    public Map<String, Object> currentUser(SecurityUtil.TokenClaims claims) {
        AppUser user = userRepo.findById(claims.userId())
                .orElseThrow(() -> new ApiException("INVALID_TOKEN", "User not found.", HttpStatus.UNAUTHORIZED));
        String orgName = orgRepo.findById(user.getTenantId()).map(Organization::getName).orElse("");
        return toUserMap(user, orgName);
    }

    public List<Workspace> listWorkspaces(String tenantId) {
        return workspaceRepo.findByTenantIdOrderByCreatedAtDesc(tenantId);
    }

    @Transactional
    public Workspace createWorkspace(String tenantId, String actorId, String name, String description) {
        Workspace ws = workspaceRepo.save(new Workspace("ws_" + shortId(), tenantId, name.trim(), description));
        recordAudit(tenantId, actorId, "workspace.created", "workspace", ws.getId());
        return ws;
    }

    public List<Project> listProjects(String tenantId) {
        return projectRepo.findByTenantIdOrderByCreatedAtDesc(tenantId);
    }

    @Transactional
    public Project createProject(String tenantId, String actorId, String workspaceId, String name, String description) {
        workspaceRepo.findByIdAndTenantId(workspaceId, tenantId)
                .orElseThrow(() -> new ApiException("NOT_FOUND", "Workspace not found.", HttpStatus.NOT_FOUND));
        Project proj = projectRepo.save(new Project("proj_" + shortId(), tenantId, workspaceId, name.trim(), description));
        recordAudit(tenantId, actorId, "project.created", "project", proj.getId());
        return proj;
    }

    public List<SourceConnection> listConnections(String tenantId, String projectId) {
        requireProject(tenantId, projectId);
        return connRepo.findByTenantIdAndProjectIdOrderByCreatedAtDesc(tenantId, projectId);
    }

    @Transactional
    public SourceConnection createConnection(
            String tenantId, String actorId, String projectId, String provider, String name, String authType) {
        requireProject(tenantId, projectId);
        String id = "conn_" + shortId();
        String secretRef = "local-vault://" + provider + "/" + id;
        SourceConnection conn = connRepo.save(
                new SourceConnection(id, tenantId, projectId, provider, name.trim(), authType, secretRef));
        recordAudit(tenantId, actorId, "connection.created", "source_connection", id);
        return conn;
    }

    public List<AuditEvent> listAuditEvents(String tenantId) {
        return auditRepo.findTop100ByTenantIdOrderByTimestampDesc(tenantId);
    }

    private void requireProject(String tenantId, String projectId) {
        projectRepo.findByIdAndTenantId(projectId, tenantId)
                .orElseThrow(() -> new ApiException("ACCESS_DENIED", "Not authorized to access this project.", HttpStatus.FORBIDDEN));
    }

    public void recordAudit(String tenantId, String actorId, String action, String resourceType, String resourceId) {
        auditRepo.save(new AuditEvent(UUID.randomUUID().toString(), tenantId, actorId, action, resourceType, resourceId));
    }

    private Map<String, Object> toUserMap(AppUser user, String orgName) {
        return Map.of(
                "id", user.getId(),
                "email", user.getEmailNormalized(),
                "display_name", user.getDisplayName(),
                "tenant_id", user.getTenantId(),
                "organization_name", orgName,
                "role", user.getRole()
        );
    }

    private String shortId() {
        return UUID.randomUUID().toString().replace("-", "").substring(0, 12);
    }
}
