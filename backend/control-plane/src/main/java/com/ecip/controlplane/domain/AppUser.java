package com.ecip.controlplane.domain;

import jakarta.persistence.*;
import java.time.Instant;

@Entity
@Table(name = "users")
public class AppUser {
    @Id
    private String id;
    @Column(nullable = false, unique = true)
    private String emailNormalized;
    @Column(nullable = false)
    private String displayName;
    @Column(nullable = false)
    private String passwordHash;
    @Column(nullable = false)
    private String tenantId;
    @Column(nullable = false)
    private String role;
    @Column(nullable = false)
    private String status = "active";
    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public AppUser() {}
    public AppUser(String id, String emailNormalized, String displayName, String passwordHash, String tenantId, String role) {
        this.id = id;
        this.emailNormalized = emailNormalized;
        this.displayName = displayName;
        this.passwordHash = passwordHash;
        this.tenantId = tenantId;
        this.role = role;
    }

    public String getId() { return id; }
    public String getEmailNormalized() { return emailNormalized; }
    public String getDisplayName() { return displayName; }
    public String getPasswordHash() { return passwordHash; }
    public String getTenantId() { return tenantId; }
    public String getRole() { return role; }
    public String getStatus() { return status; }
    public Instant getCreatedAt() { return createdAt; }
}
