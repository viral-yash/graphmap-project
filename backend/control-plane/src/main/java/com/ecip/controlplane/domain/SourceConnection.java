package com.ecip.controlplane.domain;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
@Table(name = "source_connections")
public class SourceConnection {
    @Id
    private String id;
    @Column(nullable = false)
    private String tenantId;
    @Column(nullable = false)
    private String projectId;
    @Column(nullable = false)
    private String provider;
    @Column(nullable = false)
    private String name;
    @Column(nullable = false)
    private String authType;
    @Column(nullable = false)
    private String secretRef;
    @Column(nullable = false)
    private String status = "connected";
    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public SourceConnection() {}
    public SourceConnection(String id, String tenantId, String projectId, String provider, String name, String authType, String secretRef) {
        this.id = id;
        this.tenantId = tenantId;
        this.projectId = projectId;
        this.provider = provider;
        this.name = name;
        this.authType = authType;
        this.secretRef = secretRef;
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getProjectId() { return projectId; }
    public String getProvider() { return provider; }
    public String getName() { return name; }
    public String getAuthType() { return authType; }
    public String getSecretRef() { return secretRef; }
    public String getStatus() { return status; }
    public Instant getCreatedAt() { return createdAt; }
}
