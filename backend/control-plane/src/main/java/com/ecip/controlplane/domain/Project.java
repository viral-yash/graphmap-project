package com.ecip.controlplane.domain;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
@Table(name = "projects")
public class Project {
    @Id
    private String id;
    @Column(nullable = false)
    private String tenantId;
    @Column(nullable = false)
    private String workspaceId;
    @Column(nullable = false)
    private String name;
    @Column(nullable = false)
    private String description = "";
    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public Project() {}
    public Project(String id, String tenantId, String workspaceId, String name, String description) {
        this.id = id;
        this.tenantId = tenantId;
        this.workspaceId = workspaceId;
        this.name = name;
        this.description = description != null ? description : "";
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getWorkspaceId() { return workspaceId; }
    public String getName() { return name; }
    public String getDescription() { return description; }
    public Instant getCreatedAt() { return createdAt; }
}
