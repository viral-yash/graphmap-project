package com.ecip.controlplane.repo;

import com.ecip.controlplane.domain.Workspace;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
import java.util.Optional;

public interface WorkspaceRepository extends JpaRepository<Workspace, String> {
    List<Workspace> findByTenantIdOrderByCreatedAtDesc(String tenantId);
    Optional<Workspace> findByIdAndTenantId(String id, String tenantId);
}
