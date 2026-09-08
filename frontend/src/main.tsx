import { StrictMode } from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { ThemeProvider } from './theme/ThemeContext';
import { AuthProvider } from './auth/AuthContext';
import './styles/platform.css';
import './features/assignment/assignment.css';
import './styles/auth.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <AuthProvider><BrowserRouter><App /></BrowserRouter></AuthProvider>
    </ThemeProvider>
  </StrictMode>
);
