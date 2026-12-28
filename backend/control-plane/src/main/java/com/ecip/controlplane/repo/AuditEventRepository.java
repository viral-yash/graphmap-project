package com.ecip.controlplane.repo;

import com.ecip.controlplane.domain.AuditEvent;
import org.springframework.data.jpa.repository.JpaRepository;
import java.util.List;

public interface AuditEventRepository extends JpaRepository<AuditEvent, String> {
    List<AuditEvent> findTop100ByTenantIdOrderByTimestampDesc(String tenantId);
}
