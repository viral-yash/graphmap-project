package com.ecip.controlplane.domain;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
@Table(name = "audit_events")
public class AuditEvent {
    @Id
    private String id;
    @Column(nullable = false)
    private String tenantId;
    private String actorId;
    @Column(nullable = false)
    private String action;
    @Column(nullable = false)
    private String resourceType;
    private String resourceId;
    @Column(nullable = false)
    private Instant timestamp = Instant.now();

    public AuditEvent() {}
    public AuditEvent(String id, String tenantId, String actorId, String action, String resourceType, String resourceId) {
        this.id = id;
        this.tenantId = tenantId;
        this.actorId = actorId;
        this.action = action;
        this.resourceType = resourceType;
        this.resourceId = resourceId;
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getActorId() { return actorId; }
    public String getAction() { return action; }
    public String getResourceType() { return resourceType; }
    public String getResourceId() { return resourceId; }
    public Instant getTimestamp() { return timestamp; }
}
