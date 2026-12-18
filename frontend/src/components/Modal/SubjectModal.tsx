'use client';

import { Button, Modal } from 'antd';
import type { FormData } from './types';

interface SubjectModalProps {
  isOpen: boolean;
  onClose: () => void;
  initialValues?: Partial<FormData>;
}

export default function SubjectModal({ isOpen, onClose, initialValues }: SubjectModalProps) {
  return (
    <Modal
      title={initialValues?.title || '媒体详情'}
      open={isOpen}
      onCancel={onClose}
      footer={<Button onClick={onClose}>关闭</Button>}
      centered
    >
      <p>旧 Subject 编辑表单已停用，请使用新版 Library 页面。</p>
    </Modal>
  );
}
