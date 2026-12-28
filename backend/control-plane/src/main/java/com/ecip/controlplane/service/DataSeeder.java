package com.ecip.controlplane.service;

import com.ecip.controlplane.config.SecurityUtil;
import com.ecip.controlplane.domain.*;
import com.ecip.controlplane.repo.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.CommandLineRunner;
import org.springframework.stereotype.Component;

@Component
public class DataSeeder implements CommandLineRunner {
    private static final Logger log = LoggerFactory.getLogger(DataSeeder.class);

    private final boolean autoSeed;
    private final OrganizationRepository orgRepo;
    private final AppUserRepository userRepo;
    private final WorkspaceRepository workspaceRepo;
    private final ProjectRepository projectRepo;
    private final SourceConnectionRepository connRepo;
    private final AuditEventRepository auditRepo;
    private final SecurityUtil securityUtil;

    public DataSeeder(
            @Value("${ecip.auto-seed-demo:true}") boolean autoSeed,
            OrganizationRepository orgRepo,
            AppUserRepository userRepo,
            WorkspaceRepository workspaceRepo,
            ProjectRepository projectRepo,
            SourceConnectionRepository connRepo,
            AuditEventRepository auditRepo,
            SecurityUtil securityUtil
    ) {
        this.autoSeed = autoSeed;
        this.orgRepo = orgRepo;
        this.userRepo = userRepo;
        this.workspaceRepo = workspaceRepo;
        this.projectRepo = projectRepo;
        this.connRepo = connRepo;
        this.auditRepo = auditRepo;
        this.securityUtil = securityUtil;
    }

    @Override
    public void run(String... args) {
        if (!autoSeed || orgRepo.findBySlug("acme-enterprise").isPresent()) {
            return;
        }
        String tenantId = "org_acme_demo";
        String userId = "usr_admin_demo";
        String wsId = "ws_platform_demo";
        String projId = "proj_payments_demo";

        orgRepo.save(new Organization(tenantId, "Acme Enterprise", "acme-enterprise"));
        userRepo.save(new AppUser(
                userId, "admin@ecip.local", "Alex Architect",
                securityUtil.hashPassword("ecip1234"), tenantId, "Owner"));
        workspaceRepo.save(new Workspace(wsId, tenantId, "Platform Engineering", "Core commerce and payments engineering context"));
        projectRepo.save(new Project(projId, tenantId, wsId, "Payments Platform", "Checkout, Order Orchestration, Payment Settlement, and Ledger services"));
        connRepo.save(new SourceConnection(
                "conn_github_demo", tenantId, projId, "github", "Acme GitHub Org (PAT)",
                "fine_grained_pat", "local-vault://github/acme-pat"));
        auditRepo.save(new AuditEvent("aud_seed_1", tenantId, userId, "control_plane.seeded", "organization", tenantId));
        log.info("demo_data_seeded tenant_id={}", tenantId);
    }
}
