package com.ecip.controlplane.repo;

import com.ecip.controlplane.domain.Project;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;
import java.util.Optional;

public interface ProjectRepository extends JpaRepository<Project, String> {
    List<Project> findByTenantIdOrderByCreatedAtDesc(String tenantId);
    Optional<Project> findByIdAndTenantId(String id, String tenantId);
}
