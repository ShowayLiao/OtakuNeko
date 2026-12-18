"use client";

import { useParams } from "next/navigation";
import { StyleEditor } from "@/features/Personalization/StyleEditor";

export default function EditStylePage() {
  const params = useParams<{ id: string }>();
  return <StyleEditor mode="edit" profileId={params.id} />;
}
