interface PageHeaderProps {
  title: string;
  description?: string;
}

export default function PageHeader({ title }: PageHeaderProps) {
  return (
    <header className="page-header">
      <h1>{title}</h1>
    </header>
  );
}
